# Strategy: A 1990s floor-scalper translation that jumps aboard short order-flow bursts with market orders, banks a few ticks quickly, fades the move once volume dries up, and keeps working small two-sided quotes and nudges so it is always in and out of the market.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_pos = 0
        self.idle = 0
        self.entry = None
        self.hold = 0
        self.mode = None
        self.mids = []
        self.ref_prices = []
        self.cooldown = 0
        self.last_mid = None

    # ---------- helpers ----------
    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _clip_band(self, p):
        if self.ref_prices:
            ref = float(np.mean(self.ref_prices[-300:]))
            lo, hi = ref * 0.955, ref * 1.045
            p = min(max(p, lo), hi)
        return self._rp(p)

    def _mkt(self, side, qty, pos):
        qty = int(min(qty, self.max_q))
        if side == "buy":
            qty = min(qty, self.max_pos - pos)
        else:
            qty = min(qty, self.max_pos + pos)
        if qty <= 0:
            return None
        return {"side": side, "type": "market", "qty": int(qty)}

    def _lmt(self, side, price, qty, pos):
        qty = int(min(qty, self.max_q))
        if side == "buy":
            qty = min(qty, self.max_pos - pos)
        else:
            qty = min(qty, self.max_pos + pos)
        if qty <= 0 or not (price > 0):
            return None
        return {"side": side, "type": "limit", "price": self._clip_band(price), "qty": int(qty)}

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        pos = int(obs.get("position", 0))
        tp = list(obs.get("trade_prices", []) or [])
        tv = list(obs.get("trade_volumes", []) or [])
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")

        def ok(x):
            return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

        if not ok(mid):
            if ok(bb) and ok(ba):
                mid = 0.5 * (bb + ba)
            elif tp:
                mid = float(tp[-1])
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        mid = float(mid)
        if not ok(bb):
            bb = mid - self.tick
        if not ok(ba):
            ba = mid + self.tick
        bb, ba = float(bb), float(ba)
        spread = max(ba - bb, self.tick)
        self.last_mid = mid

        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]
        if tp:
            self.ref_prices.append(float(tp[-1]))
        else:
            self.ref_prices.append(mid)
        if len(self.ref_prices) > 300:
            self.ref_prices = self.ref_prices[-300:]

        # --- book-keeping for position / entry ---
        if pos != self.prev_pos:
            self.idle = 0
            if pos == 0:
                self.entry = None
            elif self.prev_pos == 0 or np.sign(pos) != np.sign(self.prev_pos):
                self.entry = mid
                self.hold = 0
            elif abs(pos) > abs(self.prev_pos):
                add = abs(pos) - abs(self.prev_pos)
                self.entry = (self.entry * abs(self.prev_pos) + mid * add) / abs(pos) if self.entry else mid
        else:
            self.idle += 1
        self.prev_pos = pos
        if pos == 0:
            self.mode = None
            self.hold = 0
            self.entry = None
        else:
            self.hold += 1
            if self.entry is None:
                self.entry = mid
        if self.cooldown > 0:
            self.cooldown -= 1

        # --- flow signals ---
        v = np.array(tv, dtype=float) if tv else np.zeros(0)
        n = len(v)
        if n >= 4:
            k = min(10, n)
            recent = v[-k:]
            flow_s = float(recent.sum())
            abs_s = float(np.abs(recent).sum())
            avg_abs = float(np.abs(v).mean()) * k + 1e-9
            imb = flow_s / (abs_s + 1e-9)
            dry = abs_s < 0.6 * avg_abs or float(np.abs(v[-3:]).sum()) < 0.25 * avg_abs * 3 / k * 1.0
            surge = abs_s > 1.25 * avg_abs
        else:
            imb, dry, surge = 0.0, False, False

        move5 = (mid - self.mids[-6]) / self.tick if len(self.mids) > 6 else 0.0
        move15 = (mid - self.mids[-16]) / self.tick if len(self.mids) > 16 else 0.0
        sp_t = spread / self.tick
        burst_thr = max(2.0, sp_t)

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = sum(q for _, q in bids[:3]) if bids else 0
        aq = sum(q for _, q in asks[:3]) if asks else 0
        book_imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        burst_up = surge and imb > 0.45 and move5 >= burst_thr
        burst_dn = surge and imb < -0.45 and move5 <= -burst_thr

        orders = []
        target = max(3.0, 1.5 * sp_t)   # a few ticks
        stop = 2.0 * target
        max_hold = 40                   # home before the rain

        # --- manage open position ---
        if pos != 0 and self.entry is not None:
            sgn = 1 if pos > 0 else -1
            pnl_t = (mid - self.entry) / self.tick * sgn
            exit_now = False
            if pnl_t >= target or pnl_t <= -stop or self.hold >= max_hold:
                exit_now = True
            if self.mode == "burst" and dry and pnl_t > 0:
                exit_now = True
            # burst reversing against us
            if (pos > 0 and burst_dn) or (pos < 0 and burst_up):
                exit_now = True
            if exit_now:
                side = "sell" if pos > 0 else "buy"
                rem = abs(pos)
                while rem > 0 and len(orders) < self.max_orders:
                    q = min(rem, self.max_q)
                    o = self._mkt(side, q, pos)
                    if o is None:
                        break
                    orders.append(o)
                    pos += -q if side == "sell" else q
                    rem -= q
                # after flattening a burst trade into dry volume, fade it
                if self.mode == "burst" and dry and abs(move15) >= 3:
                    fside = "sell" if move15 > 0 else "buy"
                    o = self._mkt(fside, 4, pos)
                    if o:
                        orders.append(o)
                        self.mode = "fade"
                else:
                    self.mode = None
                self.cooldown = 1
                return orders

        # --- new burst entry: go with the big houses ---
        if burst_up and pos < 40 and self.cooldown == 0:
            q = 8 if pos >= 0 else min(self.max_q, abs(pos) + 6)
            o = self._mkt("buy", q, pos)
            if o:
                orders.append(o)
                self.mode = "burst"
                return orders
        if burst_dn and pos > -40 and self.cooldown == 0:
            q = 8 if pos <= 0 else min(self.max_q, abs(pos) + 6)
            o = self._mkt("sell", q, pos)
            if o:
                orders.append(o)
                self.mode = "burst"
                return orders

        # --- fade when the burst has died ---
        if dry and abs(move15) >= 4 and abs(pos) <= 10 and self.cooldown == 0:
            side = "sell" if move15 > 0 else "buy"
            if (side == "sell" and pos <= 0) or (side == "buy" and pos >= 0) or pos == 0:
                o = self._mkt(side, 4, pos)
                if o:
                    orders.append(o)
                    self.mode = "fade"
                    return orders

        # --- otherwise: work the pit, small two-sided quotes skewed by inventory ---
        skew = pos / float(self.max_pos)
        bid_q = max(1, int(round(3 * (1 - skew))))
        ask_q = max(1, int(round(3 * (1 + skew))))
        if pos < 30:
            o = self._lmt("buy", bb, bid_q, pos)
            if o:
                orders.append(o)
        if pos > -30:
            o = self._lmt("sell", ba, ask_q, pos)
            if o:
                orders.append(o)

        # --- never stand idle: a quick nudge every few steps ---
        if self.idle >= 2 and len(orders) < self.max_orders:
            if pos != 0 and (self.hold > 10 or abs(pos) > 20):
                side = "sell" if pos > 0 else "buy"
                q = min(abs(pos), 3)
            else:
                lean = book_imb + 0.5 * imb
                if abs(lean) < 0.05:
                    lean = np.random.choice([-1.0, 1.0])
                side = "buy" if lean > 0 else "sell"
                q = 2
            o = self._mkt(side, q, pos)
            if o:
                orders.append(o)
                if self.mode is None:
                    self.mode = "scalp"

        return orders[: self.max_orders]
