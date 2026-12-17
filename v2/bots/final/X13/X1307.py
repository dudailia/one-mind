# Strategy: Adaptive short-horizon regime trader that measures the recent lag-1 autocorrelation of mid returns (as a t-statistic over ~40 steps) and follows the last ~4-step move when returns are trending or fades it when they are reverting, tracking a fast-updating target with market orders for big gaps and touch limit orders for small ones.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.ac_window = 40
        self.short_h = 4
        self.vol_window = 30
        self.mids = []
        self.target = 0.0
        self.alpha = 0.5
        self.last_pos = None
        self.idle = 0
        self.last_mid = None
        self.last_sig = 0.0

    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _signal(self):
        n = len(self.mids)
        if n < 20:
            return 0.0
        x = np.asarray(self.mids[-(self.ac_window + 1):], dtype=float)
        r = np.diff(x)
        m = len(r)
        if m < 10:
            return 0.0
        rc = r - r.mean()
        a = rc[1:]
        b = rc[:-1]
        den = math.sqrt(float(np.sum(a * a)) * float(np.sum(b * b)))
        if den <= 1e-12:
            return 0.0
        rho = float(np.sum(a * b)) / den
        # t-statistic of the autocorrelation, shrunk to suppress noise
        t_rho = rho * math.sqrt(m - 1)
        regime = math.tanh(0.6 * t_rho)
        vr = np.diff(np.asarray(self.mids[-(self.vol_window + 1):], dtype=float))
        sd = float(np.std(vr))
        if sd <= 1e-12:
            sd = self.tick * 0.5
        h = min(self.short_h, n - 1)
        move = self.mids[-1] - self.mids[-1 - h]
        z = move / (sd * math.sqrt(h))
        return regime * math.tanh(0.9 * z)

    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            mid = obs.get("mid")
            bb = obs.get("best_bid")
            ba = obs.get("best_ask")
            have_bb = bb is not None and np.isfinite(bb) and bb > 0
            have_ba = ba is not None and np.isfinite(ba) and ba > 0
            if mid is None or not np.isfinite(mid) or mid <= 0:
                if have_bb and have_ba:
                    mid = 0.5 * (bb + ba)
                else:
                    mid = self.last_mid
            if mid is None:
                return []
            self.last_mid = float(mid)
            self.mids.append(float(mid))
            if len(self.mids) > 200:
                self.mids = self.mids[-120:]

            pos = int(obs.get("position", 0))
            if self.last_pos is not None and pos != self.last_pos:
                self.idle = 0
            else:
                self.idle += 1
            self.last_pos = pos

            sig = self._signal()
            self.last_sig = sig
            raw = 0.85 * self.max_pos * sig
            self.target += self.alpha * (raw - self.target)
            tgt = max(-self.max_pos, min(self.max_pos, self.target))
            gap = int(round(tgt - pos))

            room_buy = self.max_pos - pos
            room_sell = self.max_pos + pos

            if abs(gap) >= 4:
                q = min(abs(gap), self.max_qty)
                if gap > 0 and room_buy > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(min(q, room_buy))})
                elif gap < 0 and room_sell > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(min(q, room_sell))})
            elif abs(gap) >= 1:
                q = abs(gap)
                side = "buy" if gap > 0 else "sell"
                room = room_buy if gap > 0 else room_sell
                if room > 0:
                    if self.idle >= 2:
                        orders.append({"side": side, "type": "market", "qty": int(min(q, room))})
                    elif side == "buy" and have_bb:
                        orders.append({"side": "buy", "type": "limit",
                                       "price": self._rt(bb), "qty": int(min(q, room))})
                    elif side == "sell" and have_ba:
                        orders.append({"side": "sell", "type": "limit",
                                       "price": self._rt(ba), "qty": int(min(q, room))})
            elif self.idle >= 3:
                # On target but stalled: nudge one share in the signal's direction,
                # or toward flat if the signal is negligible.
                if abs(sig) > 0.05:
                    d = 1 if sig > 0 else -1
                else:
                    d = -1 if pos > 0 else 1
                if d > 0 and room_buy > 0:
                    orders.append({"side": "buy", "type": "market", "qty": 1})
                elif d < 0 and room_sell > 0:
                    orders.append({"side": "sell", "type": "market", "qty": 1})

            return orders[: self.max_orders]
        except Exception:
            return []
