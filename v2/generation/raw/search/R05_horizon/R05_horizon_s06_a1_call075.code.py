# Strategy: Short-horizon scalper that combines order-book imbalance, recent signed trade flow, microprice tilt and micro mean-reversion into a score, enters in its direction, and exits within 1-10 steps on time limit, stop, target or signal decay, forcing a trade whenever it has been idle for two steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.cap_pos = min(60, self.max_pos)
        self.mids = []
        self.hist_cap = 200
        self.ema_fast = None
        self.ema_slow = None

        self.last_pos = 0
        self.idle_steps = 0
        self.entry_step = None
        self.entry_price = None
        self.max_hold = 8
        self.cooldown = 0

        self.enter_th = 0.22
        self.exit_th = 0.04

    # ---------- helpers ----------
    def _vol(self):
        n = len(self.mids)
        if n < 6:
            return 2.0 * self.tick
        arr = np.array(self.mids[-50:], dtype=float)
        d = np.diff(arr)
        v = float(np.std(d)) if d.size > 1 else 0.0
        return max(v, self.tick)

    def _imbalance(self, bids, asks):
        w = [1.0, 0.6, 0.35, 0.2, 0.1]
        bq = 0.0
        aq = 0.0
        for i, lvl in enumerate(bids[:5]):
            bq += w[i] * float(lvl[1])
        for i, lvl in enumerate(asks[:5]):
            aq += w[i] * float(lvl[1])
        tot = bq + aq
        if tot <= 0:
            return 0.0
        return (bq - aq) / tot

    def _flow(self, vols):
        if not vols:
            return 0.0
        v = np.array(vols[-15:], dtype=float)
        n = v.size
        wts = np.linspace(0.4, 1.0, n)
        s = float(np.sum(wts * v))
        a = float(np.sum(wts * np.abs(v)))
        if a <= 0:
            return 0.0
        return s / a

    def _split(self, side, qty, otype, price=None):
        orders = []
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_qty)
            o = {"side": side, "type": otype, "qty": int(q)}
            if otype == "limit":
                o["price"] = round(float(price), 2)
            orders.append(o)
            qty -= q
        return orders

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")

        if bb is None or ba is None or mid is None:
            return []
        bb = float(bb)
        ba = float(ba)
        mid = float(mid)
        if not (math.isfinite(bb) and math.isfinite(ba) and math.isfinite(mid)) or ba <= bb:
            if math.isfinite(mid):
                self.mids.append(mid)
            return []
        spread = ba - bb

        # ---- bookkeeping on position changes ----
        if pos != self.last_pos:
            self.idle_steps = 0
            if self.last_pos == 0 or (pos != 0 and np.sign(pos) != np.sign(self.last_pos)):
                self.entry_step = step
                self.entry_price = mid
                self.max_hold = int(np.random.randint(5, 10))
            elif pos != 0 and abs(pos) > abs(self.last_pos) and self.entry_price is not None:
                add = abs(pos) - abs(self.last_pos)
                self.entry_price = (self.entry_price * abs(self.last_pos) + mid * add) / abs(pos)
            if pos == 0:
                self.entry_step = None
                self.entry_price = None
        else:
            self.idle_steps += 1
        self.last_pos = pos

        # ---- update history ----
        self.mids.append(mid)
        if len(self.mids) > self.hist_cap:
            self.mids = self.mids[-self.hist_cap:]
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
        else:
            self.ema_fast += 0.35 * (mid - self.ema_fast)
            self.ema_slow += 0.08 * (mid - self.ema_slow)

        vol = self._vol()

        # ---- signals ----
        imb = self._imbalance(bids, asks)
        flow = self._flow(obs.get("trade_volumes") or [])
        micro = 0.0
        if bids and asks:
            bq1 = float(bids[0][1])
            aq1 = float(asks[0][1])
            if bq1 + aq1 > 0:
                mp = (bb * aq1 + ba * bq1) / (bq1 + aq1)
                micro = float(np.clip((mp - mid) / max(spread / 2.0, self.tick), -1, 1))
        z = (mid - self.ema_slow) / (vol * 3.0)
        rev = -float(np.clip(z / 2.0, -1.0, 1.0))
        mom = 0.0
        if len(self.mids) >= 4:
            mom = float(np.clip((self.mids[-1] - self.mids[-4]) / (2.0 * vol), -1, 1))

        score = 0.35 * imb + 0.25 * flow + 0.2 * micro + 0.15 * rev + 0.05 * mom

        # ---- target position ----
        urgent = False
        target = pos
        age = (step - self.entry_step) if self.entry_step is not None else 0

        if pos != 0:
            direction = 1 if pos > 0 else -1
            pnl_move = (mid - self.entry_price) * direction if self.entry_price is not None else 0.0
            stop = max(3.0 * vol, 2.0 * spread, 3 * self.tick)
            take = max(4.0 * vol, 2.5 * spread, 4 * self.tick)
            if age >= self.max_hold or pnl_move <= -stop or pnl_move >= take:
                target = 0
                urgent = True
                self.cooldown = 1
            elif score * direction < -self.enter_th:
                # strong flip: reverse
                target = -direction * self._size(abs(score))
                urgent = True
            elif score * direction < self.exit_th:
                target = 0
                urgent = True
            else:
                desired = direction * self._size(abs(score))
                # allow scaling within the same direction, but not adding late in the hold
                if abs(desired) > abs(pos) and age >= 3:
                    desired = pos
                target = desired
        else:
            if self.cooldown > 0:
                self.cooldown -= 1
                target = 0
            elif score > self.enter_th:
                target = self._size(score)
            elif score < -self.enter_th:
                target = -self._size(-score)
            else:
                target = 0

        target = int(np.clip(target, -self.cap_pos, self.cap_pos))
        delta = target - pos

        # ---- activity enforcement ----
        if delta == 0 and self.idle_steps >= 2:
            if pos != 0:
                delta = -int(np.sign(pos)) * min(abs(pos), self.max_qty)
            else:
                d = 1 if score >= 0 else -1
                if abs(score) < 0.02:
                    d = 1 if imb >= 0 else -1
                delta = d * self.max_qty
            urgent = True

        if delta == 0:
            return []

        # ---- execution ----
        side = "buy" if delta > 0 else "sell"
        qty = abs(delta)
        aggressive = urgent or abs(score) > 0.45 or spread <= self.tick + 1e-9 and abs(score) > 0.3

        if aggressive:
            # marketable limit one tick through the touch
            if side == "buy":
                px = ba + self.tick
            else:
                px = bb - self.tick
            return self._split(side, qty, "limit", px)

        # passive / improving quote at the touch
        if side == "buy":
            px = bb + self.tick if spread > 1.5 * self.tick else bb
        else:
            px = ba - self.tick if spread > 1.5 * self.tick else ba
        return self._split(side, qty, "limit", px)

    def _size(self, strength):
        frac = float(np.clip((strength - self.enter_th) / 0.45, 0.0, 1.0))
        size = 20 + frac * (self.cap_pos - 20)
        size = int(round(size / self.max_qty)) * self.max_qty
        return int(max(self.max_qty, min(size, self.cap_pos)))
