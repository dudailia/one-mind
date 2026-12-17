# Strategy: Medium-horizon (~80-step) trend follower that scores the mid's trend by its normalised drift and path efficiency (Kaufman efficiency ratio), ignores book depth and trade-flow signs, and steps inventory toward a smoothed trend-proportional target, using market orders for large gaps and passive touch orders for small ones.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.window = 80
        self.mids = []
        self.target = 0.0
        self.alpha = 0.12
        self.last_pos = None
        self.idle = 0
        self.dither = 1
        self.last_mid = None

    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _signal(self):
        n = min(self.window, len(self.mids))
        if n < 15:
            return 0.0
        x = np.asarray(self.mids[-n:], dtype=float)
        d = np.diff(x)
        path = float(np.sum(np.abs(d)))
        net = float(x[-1] - x[0])
        sd = float(np.std(d))
        if path <= 0 or sd <= 1e-12:
            return 0.0
        er = abs(net) / path
        # Regression slope of mid on time, compared to the net move for agreement
        t = np.arange(n, dtype=float)
        t -= t.mean()
        slope = float(np.sum(t * (x - x.mean())) / np.sum(t * t))
        z_net = net / (sd * math.sqrt(n - 1))
        z_slope = slope * (n - 1) / (sd * math.sqrt(n - 1))
        z = 0.5 * z_net + 0.5 * z_slope
        if z_net * z_slope < 0:
            z *= 0.3
        eff = 0.35 + 0.65 * min(1.0, er / 0.3)
        return math.tanh(0.8 * z) * eff

    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            mid = obs.get("mid")
            bb = obs.get("best_bid")
            ba = obs.get("best_ask")
            if mid is None or not np.isfinite(mid) or mid <= 0:
                if bb and ba and np.isfinite(bb) and np.isfinite(ba) and bb > 0 and ba > 0:
                    mid = 0.5 * (bb + ba)
                else:
                    mid = self.last_mid
            if mid is None:
                return []
            self.last_mid = mid
            self.mids.append(float(mid))
            if len(self.mids) > 300:
                self.mids = self.mids[-200:]

            pos = int(obs.get("position", 0))
            if self.last_pos is not None and pos != self.last_pos:
                self.idle = 0
            else:
                self.idle += 1
            self.last_pos = pos

            sig = self._signal()
            raw = 0.9 * self.max_pos * sig
            self.target += self.alpha * (raw - self.target)
            tgt = max(-self.max_pos, min(self.max_pos, self.target))
            gap = int(round(tgt - pos))

            room_buy = self.max_pos - pos
            room_sell = self.max_pos + pos

            have_bb = bb is not None and np.isfinite(bb) and bb > 0
            have_ba = ba is not None and np.isfinite(ba) and ba > 0

            if abs(gap) >= 3:
                q = min(abs(gap), 8, self.max_qty)
                if gap > 0 and room_buy > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(min(q, room_buy))})
                elif gap < 0 and room_sell > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(min(q, room_sell))})
            elif abs(gap) >= 1:
                q = abs(gap)
                if self.idle >= 2:
                    # Keep the book of trades moving: cross for small gaps if stalled
                    side = "buy" if gap > 0 else "sell"
                    room = room_buy if gap > 0 else room_sell
                    if room > 0:
                        orders.append({"side": side, "type": "market", "qty": int(min(q, room))})
                else:
                    if gap > 0 and have_bb and room_buy > 0:
                        orders.append({"side": "buy", "type": "limit",
                                       "price": self._rt(bb), "qty": int(min(q, room_buy))})
                    elif gap < 0 and have_ba and room_sell > 0:
                        orders.append({"side": "sell", "type": "limit",
                                       "price": self._rt(ba), "qty": int(min(q, room_sell))})
            elif self.idle >= 2:
                # At target and idle: small one-share probe around target, alternating
                self.dither = -self.dither
                if self.dither > 0 and room_buy > 0:
                    orders.append({"side": "buy", "type": "market", "qty": 1})
                elif self.dither < 0 and room_sell > 0:
                    orders.append({"side": "sell", "type": "market", "qty": 1})

            # Passive trend-side quote one tick behind the touch to add size cheaply
            if len(orders) < self.max_orders and abs(sig) > 0.3:
                if sig > 0 and have_bb and pos + 2 <= self.max_pos and tgt > pos:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._rt(bb - self.tick), "qty": 2})
                elif sig < 0 and have_ba and pos - 2 >= -self.max_pos and tgt < pos:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._rt(ba + self.tick), "qty": 2})

            return orders[: self.max_orders]
        except Exception:
            return []
