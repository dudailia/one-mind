# Strategy: Fast quote-driven-move fader that measures the mid's volatility-normalised 8-step return, discounts the part explained by same-direction signed trade flow, and holds a short-lived contrarian inventory against unexplained price moves, rebalancing every step with market orders for big gaps and touch-joining limits for small ones.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.horizon = 8
        self.mids = []
        self.var = None
        self.alpha = 0.05
        self.last_pos = None
        self.idle = 0
        self.warmup = 12

    def _clip_qty(self, side, qty, pos):
        qty = int(min(qty, self.max_qty))
        if side == "buy":
            qty = min(qty, self.max_pos - pos)
        else:
            qty = min(qty, self.max_pos + pos)
        return max(0, int(qty))

    def on_tick(self, obs: dict) -> list:
        try:
            mid = float(obs.get("mid", 0.0))
            pos = int(obs.get("position", 0))
            best_bid = float(obs.get("best_bid", mid))
            best_ask = float(obs.get("best_ask", mid))
        except Exception:
            return []
        if not (mid > 0) or math.isnan(mid) or math.isinf(mid):
            return []
        if not (best_bid > 0) or math.isnan(best_bid):
            best_bid = mid - self.tick
        if not (best_ask > 0) or math.isnan(best_ask):
            best_ask = mid + self.tick
        if best_ask <= best_bid:
            best_bid = mid - self.tick / 2.0
            best_ask = mid + self.tick / 2.0

        if self.last_pos is None or pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # volatility (EWMA of squared 1-step log returns)
        if self.mids:
            prev = self.mids[-1]
            r1 = math.log(mid / prev) if prev > 0 else 0.0
            if self.var is None:
                self.var = r1 * r1
            else:
                self.var = (1 - self.alpha) * self.var + self.alpha * r1 * r1
        self.mids.append(mid)
        if len(self.mids) > 64:
            self.mids.pop(0)

        n = len(self.mids)
        floor_sd = 0.5 * self.tick / mid
        sd1 = math.sqrt(self.var) if self.var is not None else floor_sd
        sd1 = max(sd1, floor_sd)

        z = 0.0
        if n > self.horizon:
            base = self.mids[-1 - self.horizon]
            if base > 0:
                rk = math.log(mid / base)
                z = rk / (sd1 * math.sqrt(self.horizon))

        # signed flow over recent prints: flow that agrees with the move "explains" it
        vols = obs.get("trade_volumes") or []
        f = 0.0
        if len(vols) > 0:
            try:
                v = np.asarray([float(x) for x in vols[-20:]], dtype=float)
                tot = float(np.sum(np.abs(v)))
                if tot > 0:
                    f = float(np.sum(v)) / tot
            except Exception:
                f = 0.0
        sz = 1.0 if z > 0 else (-1.0 if z < 0 else 0.0)
        explained = max(0.0, sz * f)
        w = 1.0 - 0.75 * explained

        ramp = min(1.0, n / float(self.warmup))
        target = -self.max_pos * math.tanh(z * w / 1.2) * ramp
        target = int(round(max(-self.max_pos, min(self.max_pos, target))))

        gap = target - pos
        orders = []
        spread = best_ask - best_bid
        tick = self.tick

        if gap != 0:
            side = "buy" if gap > 0 else "sell"
            agap = abs(gap)
            if agap >= 4 or self.idle >= 2:
                q = self._clip_qty(side, agap, pos)
                if q > 0:
                    orders.append({"side": side, "type": "market", "qty": q})
                rest = agap - q
                if rest > 0:
                    pos_after = pos + (q if side == "buy" else -q)
                    q2 = self._clip_qty(side, rest, pos_after)
                    if q2 > 0:
                        px = best_bid if side == "buy" else best_ask
                        orders.append({"side": side, "type": "limit",
                                       "price": round(px, 2), "qty": q2})
            else:
                q = self._clip_qty(side, agap, pos)
                if q > 0:
                    if side == "buy":
                        px = best_bid + tick if spread >= 2.5 * tick else best_bid
                    else:
                        px = best_ask - tick if spread >= 2.5 * tick else best_ask
                    orders.append({"side": side, "type": "limit",
                                   "price": round(px, 2), "qty": q})
        else:
            if self.idle >= 2:
                # decay inventory toward flat (or open a tiny fade) to stay active
                if pos > 0:
                    side = "sell"
                elif pos < 0:
                    side = "buy"
                else:
                    side = "sell" if z > 0 else "buy"
                q = self._clip_qty(side, 1, pos)
                if q > 0:
                    orders.append({"side": side, "type": "market", "qty": q})
            else:
                qb = self._clip_qty("buy", 2, pos)
                qs = self._clip_qty("sell", 2, pos)
                if qb > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(best_bid, 2), "qty": qb})
                if qs > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(best_ask, 2), "qty": qs})

        return orders[: self.max_orders]
