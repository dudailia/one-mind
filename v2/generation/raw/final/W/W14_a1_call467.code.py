# Strategy: Signed-jump (realized semivariance asymmetry) contrarian that z-scores the imbalance between upside and downside squared mid returns over a ~60-step window against its own history and leans against whichever side's moves have been more violent, stepping toward a continuous target with passive touch quotes and small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.window = 60
        self.sig_window = 300
        self.mids = []
        self.sig_hist = []
        self.last_pos = None
        self.idle = 0
        self.dither = 1

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")

        # idle tracking
        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        if mid > 0 and math.isfinite(mid):
            self.mids.append(mid)
            if len(self.mids) > self.window + 5:
                self.mids = self.mids[-(self.window + 5):]

        # --- signal: signed jump variation ---
        z = 0.0
        if len(self.mids) >= 15:
            m = np.asarray(self.mids[-(self.window + 1):], dtype=float)
            r = np.diff(np.log(m))
            rp = float(np.sum(np.square(r[r > 0])))
            rn = float(np.sum(np.square(r[r < 0])))
            rv = rp + rn
            s = (rp - rn) / rv if rv > 1e-14 else 0.0
            self.sig_hist.append(s)
            if len(self.sig_hist) > self.sig_window:
                self.sig_hist = self.sig_hist[-self.sig_window:]
            if len(self.sig_hist) >= 30:
                h = np.asarray(self.sig_hist, dtype=float)
                sd = float(np.std(h))
                if sd > 1e-9:
                    z = (s - float(np.mean(h))) / sd
                else:
                    z = s * 3.0
            else:
                z = s * 3.0
        if not math.isfinite(z):
            z = 0.0
        z = max(-4.0, min(4.0, z))

        # contrarian: lean against the side with more violent moves
        target = int(round(-0.9 * self.max_pos * math.tanh(z / 1.5)))
        target = max(-self.max_pos, min(self.max_pos, target))
        gap = target - pos

        orders = []
        have_book = (best_bid is not None and best_ask is not None
                     and best_bid > 0 and best_ask > 0 and best_ask >= best_bid)

        if abs(gap) >= 4 or self.idle >= 2:
            if gap != 0:
                side = "buy" if gap > 0 else "sell"
                qty = min(abs(gap), self.max_q if abs(gap) >= 4 else 2)
                qty = max(1, min(qty, 5 if abs(gap) < 12 else self.max_q))
            else:
                # at target but idle: small nudge in the signal direction, alternating if flat signal
                if z > 0.1:
                    side = "sell"
                elif z < -0.1:
                    side = "buy"
                else:
                    side = "buy" if self.dither > 0 else "sell"
                    self.dither = -self.dither
                if side == "buy" and pos >= self.max_pos:
                    side = "sell"
                if side == "sell" and pos <= -self.max_pos:
                    side = "buy"
                qty = 1
            orders.append({"side": side, "type": "market", "qty": int(qty)})
            gap_after = gap - (qty if side == "buy" else -qty)
        else:
            gap_after = gap

        # passive quotes at the touch toward target
        if have_book:
            if gap_after > 0:
                q = min(gap_after, self.max_q)
                orders.append({"side": "buy", "type": "limit",
                               "price": self._rp(best_bid), "qty": int(q)})
            elif gap_after < 0:
                q = min(-gap_after, self.max_q)
                orders.append({"side": "sell", "type": "limit",
                               "price": self._rp(best_ask), "qty": int(q)})
            else:
                # small two-sided quote around target to keep turning over
                if pos < self.max_pos:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._rp(best_bid), "qty": 1})
                if pos > -self.max_pos:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._rp(best_ask), "qty": 1})

        return orders[: self.max_orders]
