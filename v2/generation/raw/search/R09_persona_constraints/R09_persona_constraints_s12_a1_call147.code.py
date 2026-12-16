# Strategy: Rules-based channel-breakout trend follower that enters on breaks of the recent high/low, scales in by fixed units, and exits mechanically on a channel stop, a volatility stop, or a holding-time limit of about 10 steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # "The system" parameters
        self.entry_n = 20        # breakout channel length
        self.exit_n = 8          # opposite-side exit channel length
        self.unit = 30           # core position size
        self.pyramid_cap = 60    # max size when adding to winners
        self.max_hold = 10       # time stop
        self.dead_trade = 6      # cut a trade that has not moved by this age
        self.max_flat = 2        # never sit out longer than this

        self.mids = []
        self.prev_pos = 0
        self.hold = 0
        self.flat_count = 0
        self.entry_price = None
        self.last_add_price = None

    # ---------- helpers ----------
    def _atr(self):
        m = self.mids[-(self.entry_n + 1):]
        if len(m) < 3:
            return max(self.tick * 5, 1e-6)
        d = np.abs(np.diff(np.asarray(m, dtype=float)))
        return max(float(np.mean(d)), self.tick)

    def _market(self, side, qty):
        orders = []
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": q})
            qty -= q
        return orders

    def _flatten(self, pos):
        if pos > 0:
            return self._market("sell", pos)
        if pos < 0:
            return self._market("buy", -pos)
        return []

    def _add(self, direction, pos, obs):
        room = self.max_pos - abs(pos)
        q = min(self.max_qty, room)
        if q <= 0:
            return []
        side = "buy" if direction > 0 else "sell"
        return self._market(side, q)

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            mid = float(obs.get("mid", 0.0) or 0.0)
            if not math.isfinite(mid) or mid <= 0:
                bb = float(obs.get("best_bid", 0.0) or 0.0)
                ba = float(obs.get("best_ask", 0.0) or 0.0)
                if bb > 0 and ba > 0:
                    mid = 0.5 * (bb + ba)
                elif self.mids:
                    mid = self.mids[-1]
                else:
                    return []
            pos = int(obs.get("position", 0))

            # ---- bookkeeping: how long have I held this position ----
            ps = (pos > 0) - (pos < 0)
            pps = (self.prev_pos > 0) - (self.prev_pos < 0)
            if ps == 0:
                self.hold = 0
                self.flat_count += 1
                self.entry_price = None
                self.last_add_price = None
            elif ps != pps:
                self.hold = 1
                self.flat_count = 0
                self.entry_price = mid
                self.last_add_price = mid
            else:
                self.hold += 1
            self.prev_pos = pos

            hist = self.mids
            self.mids.append(mid)
            if len(self.mids) > 200:
                self.mids = self.mids[-200:]

            atr = self._atr()
            orders = []

            # ---- FLAT: look for a breakout, never sit idle long ----
            if pos == 0:
                if len(hist) < 3:
                    direction = 1 if np.random.rand() < 0.5 else -1
                    return self._add(direction, pos, obs)
                window = hist[-self.entry_n:]
                hi = max(window)
                lo = min(window)
                direction = 0
                if mid > hi:
                    direction = 1          # breakout above recent high: buy
                elif mid < lo:
                    direction = -1         # breakdown below recent low: sell
                elif self.flat_count >= self.max_flat:
                    # no exceptions, no waiting: side with where price sits in the channel
                    centre = 0.5 * (hi + lo)
                    if mid > centre:
                        direction = 1
                    elif mid < centre:
                        direction = -1
                    else:
                        direction = 1 if np.random.rand() < 0.5 else -1
                if direction != 0:
                    orders = self._add(direction, pos, obs)
                return orders

            # ---- IN A POSITION: rules decide by position and holding time ----
            d = ps
            entry = self.entry_price if self.entry_price is not None else mid
            pnl_move = (mid - entry) * d

            # 1. Time stop: the system holds about 10 steps at most
            if self.hold >= self.max_hold:
                return self._flatten(pos)

            # 2. Volatility stop: small fixed risk per trade
            if pnl_move < -2.0 * atr:
                return self._flatten(pos)

            # 3. Channel stop: price breaks the opposite short channel
            if len(hist) >= 3 and self.hold >= 2:
                ex = hist[-self.exit_n:]
                if d > 0 and mid < min(ex):
                    return self._flatten(pos)
                if d < 0 and mid > max(ex):
                    return self._flatten(pos)

            # 4. Dead trade: no trend showed up, take the small loss and move on
            if self.hold >= self.dead_trade and pnl_move <= 0.5 * atr:
                return self._flatten(pos)

            # 5. Build the core unit step by step
            if abs(pos) < self.unit:
                return self._add(d, pos, obs)

            # 6. Pyramid into winners: let the big trend pay for the losses
            last_add = self.last_add_price if self.last_add_price is not None else entry
            if abs(pos) < self.pyramid_cap and (mid - last_add) * d >= 1.0 * atr:
                self.last_add_price = mid
                return self._add(d, pos, obs)

            # 7. Trim into the late phase of the hold so the exit is staged
            if self.hold >= self.max_hold - 2 and abs(pos) > self.max_qty:
                side = "sell" if d > 0 else "buy"
                return self._market(side, self.max_qty)

            return orders
        except Exception:
            return []
