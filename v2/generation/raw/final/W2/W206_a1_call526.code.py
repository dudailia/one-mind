# Strategy: Slow anchored-reference reverter that tracks a ~300-step rolling average of mid prices (approximating the exchange's band reference), sets a contrarian target inventory from the volatility-normalised distance of the mid from that anchor, and walks toward it with touch-priced limit orders, small market orders when the gap is large, and tiny probe trades to stay active.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.window = 300
        self.mids = []
        self.last_pos = None
        self.idle = 0
        self.flip = 1
        self.z_scale = 2.0
        self.big_gap = 15

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _clip_qty(self, side, qty, pos):
        if side == "buy":
            room = self.max_pos - pos
        else:
            room = self.max_pos + pos
        return int(max(0, min(qty, self.max_qty, room)))

    def on_tick(self, obs: dict) -> list:
        try:
            mid = float(obs.get("mid", 0.0) or 0.0)
            pos = int(obs.get("position", 0) or 0)
            best_bid = obs.get("best_bid", None)
            best_ask = obs.get("best_ask", None)
            if not (mid > 0) or math.isnan(mid) or math.isinf(mid):
                return []
            best_bid = float(best_bid) if best_bid and best_bid > 0 else mid - self.tick
            best_ask = float(best_ask) if best_ask and best_ask > 0 else mid + self.tick
            if best_ask <= best_bid:
                best_ask = best_bid + self.tick

            # activity tracking
            if self.last_pos is not None and pos != self.last_pos:
                self.idle = 0
            else:
                self.idle += 1
            self.last_pos = pos

            self.mids.append(mid)
            if len(self.mids) > self.window:
                self.mids = self.mids[-self.window:]

            n = len(self.mids)
            target = 0
            if n >= 20:
                arr = np.asarray(self.mids, dtype=float)
                ref = float(arr.mean())
                diffs = np.diff(arr)
                step_vol = float(diffs.std()) if diffs.size > 1 else 0.0
                horizon = min(60.0, max(10.0, n / 5.0))
                sigma = max(step_vol * math.sqrt(horizon), 2.0 * self.tick, 1e-4 * mid)
                z = (mid - ref) / sigma
                # warm-up ramp so the anchor is trusted only once it is meaningful
                conf = min(1.0, n / 120.0)
                target = int(round(-self.max_pos * conf * math.tanh(z / self.z_scale)))
                target = max(-self.max_pos, min(self.max_pos, target))

            gap = target - pos
            orders = []

            if abs(gap) >= self.big_gap:
                side = "buy" if gap > 0 else "sell"
                q = self._clip_qty(side, abs(gap), pos)
                if q > 0:
                    orders.append({"side": side, "type": "market", "qty": q})
                    rest = abs(gap) - q
                    newpos = pos + (q if side == "buy" else -q)
                    q2 = self._clip_qty(side, rest, newpos)
                    if q2 > 0:
                        price = best_bid if side == "buy" else best_ask
                        orders.append({"side": side, "type": "limit",
                                       "price": self._rp(price), "qty": q2})
            elif abs(gap) >= 1:
                side = "buy" if gap > 0 else "sell"
                if self.idle >= 2:
                    q = self._clip_qty(side, min(3, abs(gap)), pos)
                    if q > 0:
                        orders.append({"side": side, "type": "market", "qty": q})
                    rest = abs(gap) - q
                    newpos = pos + (q if side == "buy" else -q)
                    q2 = self._clip_qty(side, rest, newpos)
                    if q2 > 0:
                        price = best_bid if side == "buy" else best_ask
                        orders.append({"side": side, "type": "limit",
                                       "price": self._rp(price), "qty": q2})
                else:
                    q = self._clip_qty(side, abs(gap), pos)
                    if q > 0:
                        price = best_bid if side == "buy" else best_ask
                        orders.append({"side": side, "type": "limit",
                                       "price": self._rp(price), "qty": q})
            else:
                if self.idle >= 2:
                    side = "buy" if self.flip > 0 else "sell"
                    if self._clip_qty(side, 1, pos) == 0:
                        side = "sell" if side == "buy" else "buy"
                    q = self._clip_qty(side, 1, pos)
                    if q > 0:
                        orders.append({"side": side, "type": "market", "qty": q})
                    self.flip = -self.flip

            return orders[: self.max_orders]
        except Exception:
            return []
