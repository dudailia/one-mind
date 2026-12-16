# Strategy: Liquidity-wall trader that diffs successive 5-level book snapshots to find large, persistent resting orders, leans toward nearby support walls and away from nearby resistance walls, and switches to following the break when a wall is traded through, eroded or pulled.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # per-level memory: price_int -> [ema_qty, age, last_qty]
        self.bid_lv = {}
        self.ask_lv = {}
        self.avg_lvl = None          # running average resting size per level

        self.evt = 0.0               # decayed wall-break / pull event memory (+ bullish)
        self.evt_decay = 0.92
        self.erode = 0.0             # decayed wall-erosion signal (+ bullish)
        self.erode_decay = 0.8

        self.ref_ema = None
        self.ref_alpha = 2.0 / (300 + 1)

        self.prev_target = 0.0
        self.last_pos = 0
        self.idle = 0

    # ------------------------------------------------------------------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _strength(self, ema_q, age):
        if self.avg_lvl is None or self.avg_lvl <= 0:
            return 0.0
        rel = ema_q / self.avg_lvl
        return max(0.0, rel - 1.5) * min(age, 20) / 20.0

    def _run(self, obs):
        tick = self.tick
        mid = float(obs.get("mid", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        if mid <= 0 or best_bid <= 0 or best_ask <= 0 or best_ask < best_bid:
            return []
        if not bids or not asks:
            return []

        # reference-price proxy for band awareness
        tp = obs.get("trade_prices") or []
        px_ref = float(np.mean(tp[-10:])) if len(tp) > 0 else mid
        if self.ref_ema is None:
            self.ref_ema = px_ref
        else:
            self.ref_ema += self.ref_alpha * (px_ref - self.ref_ema)

        # ---------------- book snapshot ----------------
        new_b = {}
        for p, q in bids:
            k = int(round(float(p) / tick))
            new_b[k] = new_b.get(k, 0.0) + float(q)
        new_a = {}
        for p, q in asks:
            k = int(round(float(p) / tick))
            new_a[k] = new_a.get(k, 0.0) + float(q)

        all_q = list(new_b.values()) + list(new_a.values())
        mq = float(np.mean(all_q)) if all_q else 1.0
        if self.avg_lvl is None:
            self.avg_lvl = max(mq, 1e-6)
        else:
            self.avg_lvl += 0.03 * (mq - self.avg_lvl)

        bb_i = int(round(best_bid / tick))
        ba_i = int(round(best_ask / tick))
        low_b = min(new_b.keys())
        high_a = max(new_a.keys())

        self.evt *= self.evt_decay
        self.erode *= self.erode_decay

        # ---------- bid side: disappearance & erosion ----------
        for k, (ema_q, age, last_q) in self.bid_lv.items():
            st = self._strength(ema_q, age)
            if st <= 0 or age < 3:
                continue
            if k not in new_b:
                if bb_i < k:
                    self.evt -= 1.0 * st          # support traded through: breakdown
                elif k >= low_b:
                    self.evt -= 0.4 * st          # support pulled while in view
            else:
                q = new_b[k]
                if last_q > 0 and q < last_q:
                    self.erode -= st * (last_q - q) / last_q
                elif last_q > 0 and q > last_q and k == bb_i:
                    self.erode += 0.3 * st * min(1.0, (q - last_q) / last_q)  # replenished support

        # ---------- ask side ----------
        for k, (ema_q, age, last_q) in self.ask_lv.items():
            st = self._strength(ema_q, age)
            if st <= 0 or age < 3:
                continue
            if k not in new_a:
                if ba_i > k:
                    self.evt += 1.0 * st          # resistance traded through: breakout
                elif k <= high_a:
                    self.evt += 0.4 * st          # resistance pulled
            else:
                q = new_a[k]
                if last_q > 0 and q < last_q:
                    self.erode += st * (last_q - q) / last_q
                elif last_q > 0 and q > last_q and k == ba_i:
                    self.erode -= 0.3 * st * min(1.0, (q - last_q) / last_q)

        # ---------- update level memory ----------
        nb = {}
        for k, q in new_b.items():
            if k in self.bid_lv:
                e, a, _ = self.bid_lv[k]
                nb[k] = [e + 0.3 * (q - e), a + 1, q]
            else:
                nb[k] = [q, 1, q]
        na = {}
        for k, q in new_a.items():
            if k in self.ask_lv:
                e, a, _ = self.ask_lv[k]
                na[k] = [e + 0.3 * (q - e), a + 1, q]
            else:
                na[k] = [q, 1, q]
        self.bid_lv = nb
        self.ask_lv = na

        # ---------- barrier signal from standing walls ----------
        mid_i = mid / tick
        sup = 0.0
        for k, (e, a, _) in nb.items():
            st = self._strength(e, a)
            if st > 0:
                sup += st / (1.0 + max(0.0, mid_i - k))
        res = 0.0
        for k, (e, a, _) in na.items():
            st = self._strength(e, a)
            if st > 0:
                res += st / (1.0 + max(0.0, k - mid_i))
        barrier = math.tanh((sup - res) / 0.6)

        evt_sig = math.tanh(self.evt / 0.8)
        erode_sig = math.tanh(self.erode / 0.6)

        # instantaneous touch-size skew (fast component keeps the book view live)
        qb = float(new_b.get(bb_i, 0.0))
        qa = float(new_a.get(ba_i, 0.0))
        touch = (qb - qa) / (qb + qa) if (qb + qa) > 0 else 0.0

        # breaks dominate standing barriers when recent
        w_evt = 0.9
        w_bar = 0.6 * (1.0 - 0.5 * min(1.0, abs(evt_sig)))
        s = w_bar * barrier + w_evt * evt_sig + 0.5 * erode_sig + 0.2 * touch
        s = max(-1.0, min(1.0, s))
        target = s * self.max_pos

        # price-band awareness
        if self.ref_ema and self.ref_ema > 0:
            dev = (mid - self.ref_ema) / self.ref_ema
            if dev > 0.035 and target > 0:
                target *= max(0.0, (0.048 - dev) / 0.013)
            elif dev < -0.035 and target < 0:
                target *= max(0.0, (dev + 0.048) / 0.013)

        target = 0.6 * target + 0.4 * self.prev_target
        self.prev_target = target
        tgt = int(round(max(-self.max_pos, min(self.max_pos, target))))

        # ---------------- execution ----------------
        orders = []
        diff = tgt - pos
        spread = best_ask - best_bid

        def rp(p):
            return round(round(p / tick) * tick, 2)

        def cq(q):
            return int(max(0, min(self.max_qty, q)))

        def passive(side, q):
            if q <= 0:
                return
            if side == "buy":
                px = best_bid + tick if spread > 1.5 * tick else best_bid
            else:
                px = best_ask - tick if spread > 1.5 * tick else best_ask
            orders.append({"side": side, "type": "limit", "price": rp(px), "qty": q})

        if abs(diff) >= 3:
            side = "buy" if diff > 0 else "sell"
            q = cq(abs(diff))
            orders.append({"side": side, "type": "market", "qty": q})
            rem = abs(diff) - q
            while rem > 0 and len(orders) < 3:
                q2 = cq(rem)
                passive(side, q2)
                rem -= q2
        elif diff != 0:
            side = "buy" if diff > 0 else "sell"
            q = cq(abs(diff))
            if self.idle >= 2:
                orders.append({"side": side, "type": "market", "qty": q})
            else:
                passive(side, q)
        else:
            # at target: two-sided passive quotes sized by wall bias
            bq = 2 + (1 if s > 0.1 else 0)
            sq = 2 + (1 if s < -0.1 else 0)
            if pos < self.max_pos:
                orders.append({"side": "buy", "type": "limit", "price": rp(best_bid), "qty": bq})
            if pos > -self.max_pos:
                orders.append({"side": "sell", "type": "limit", "price": rp(best_ask), "qty": sq})
            if self.idle >= 2:
                if pos >= self.max_pos:
                    side = "sell"
                elif pos <= -self.max_pos:
                    side = "buy"
                else:
                    side = "buy" if s >= 0 else "sell"
                orders.append({"side": side, "type": "market", "qty": 1})

        return orders[: self.max_orders]
