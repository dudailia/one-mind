# Strategy: Slow anchor-reversion trader that tracks its own estimate of the exchange's ~300-step reference price, z-scores the mid's deviation from it against that deviation's long-run history, and works a contrarian position toward the anchor with inside-spread limits, plus small market orders only when the anchor gap is large or it has been flat-handed too long.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.window = 300
        self.step_prices = []      # per-step average of newly printed trades
        self.step_counts = []
        self.dev_hist = []         # history of relative deviation from anchor
        self.prev_trades = []
        self.last_pos = None
        self.idle = 0
        self.last_mid = None

    def _new_trades(self, prices):
        p = self.prev_trades
        n = list(prices)
        if not p:
            return n
        if len(n) < 50 and len(n) >= len(p) and n[:len(p)] == p:
            return n[len(p):]
        L = len(p)
        for s in range(0, L + 1):
            seg = p[s:]
            m = len(seg)
            if m <= len(n) and n[:m] == seg:
                return n[m:]
        return n

    def _round(self, x):
        return round(round(x / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            pos = int(obs.get("position", 0))
            bb = obs.get("best_bid")
            ba = obs.get("best_ask")
            mid = obs.get("mid")
            if mid is None or not np.isfinite(mid) or mid <= 0:
                if bb and ba:
                    mid = 0.5 * (bb + ba)
                elif self.last_mid is not None:
                    mid = self.last_mid
                else:
                    return []
            self.last_mid = mid

            # idle tracking (based on actual position changes)
            if self.last_pos is None or pos == self.last_pos:
                self.idle += 1
            else:
                self.idle = 0
            self.last_pos = pos

            # update anchor estimate from newly printed trades
            prices = obs.get("trade_prices") or []
            new = self._new_trades(prices)
            self.prev_trades = list(prices)
            if new:
                self.step_prices.append(float(np.mean(new)))
                self.step_counts.append(len(new))
            if len(self.step_prices) > self.window:
                self.step_prices = self.step_prices[-self.window:]
                self.step_counts = self.step_counts[-self.window:]

            if self.step_prices:
                w = np.asarray(self.step_counts, dtype=float)
                anchor = float(np.dot(np.asarray(self.step_prices), w) / max(w.sum(), 1.0))
            elif prices:
                anchor = float(np.mean(prices))
            else:
                anchor = mid

            d = (mid - anchor) / anchor
            self.dev_hist.append(d)
            if len(self.dev_hist) > 600:
                self.dev_hist = self.dev_hist[-600:]

            if len(self.dev_hist) >= 40:
                sd = float(np.std(self.dev_hist))
                sd = max(sd, 0.002)
            else:
                sd = 0.008
            z = d / sd
            # extra urgency near the exchange's 5% band edge
            edge = max(0.0, abs(d) - 0.03) / 0.02
            strength = math.tanh(z / 1.6) + math.copysign(min(edge, 1.0) * 0.5, z) if z != 0 else 0.0
            strength = max(-1.0, min(1.0, strength))
            target = int(round(-self.max_pos * strength))
            target = max(-self.max_pos, min(self.max_pos, target))

            gap = target - pos

            if bb is None or ba is None or not np.isfinite(bb) or not np.isfinite(ba) or ba <= bb:
                bb = mid - self.tick
                ba = mid + self.tick
            spread = ba - bb

            n_orders = 0
            # passive working of the gap, pricing inside the spread when possible
            if abs(gap) >= 2:
                qty = min(abs(gap), self.max_qty)
                if gap > 0:
                    px = bb + self.tick if spread > 1.5 * self.tick else bb
                    orders.append({"side": "buy", "type": "limit", "price": self._round(px), "qty": int(qty)})
                else:
                    px = ba - self.tick if spread > 1.5 * self.tick else ba
                    orders.append({"side": "sell", "type": "limit", "price": self._round(px), "qty": int(qty)})
                n_orders += 1

            # aggressive leg only for large anchor gaps
            if abs(gap) > 25 and n_orders < self.max_orders:
                mq = min(self.max_qty, max(1, int(abs(gap) * 0.2)))
                orders.append({"side": "buy" if gap > 0 else "sell", "type": "market", "qty": int(mq)})
                n_orders += 1
            elif self.idle >= 2 and n_orders < self.max_orders:
                # keep active: nudge toward anchor-implied direction
                if gap != 0:
                    side = "buy" if gap > 0 else "sell"
                else:
                    side = "buy" if z < 0 else "sell"
                    if pos >= self.max_pos:
                        side = "sell"
                    elif pos <= -self.max_pos:
                        side = "buy"
                q = min(self.max_qty, max(1, min(3, abs(gap) if gap != 0 else 2)))
                orders.append({"side": side, "type": "market", "qty": int(q)})
                n_orders += 1
        except Exception:
            return []
        return orders
