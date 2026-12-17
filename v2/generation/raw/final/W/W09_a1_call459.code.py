# Strategy: Higher-moment asymmetry trader that measures the realized signed-jump ratio (up-semivariance minus down-semivariance over total variance) and the realized skewness of one-step mid returns over ~60 and ~150 step windows, then leans against lopsided return distributions by stepping its position toward a continuous contrarian target.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.sig_ema = 0.0
        self.alpha = 0.25
        self.w_short = 60
        self.w_long = 150
        self.last_pos = None
        self.idle = 0
        self.gain = 2.2

    def _features(self):
        m = np.asarray(self.mids, dtype=float)
        if m.size < 12:
            return None
        r = np.diff(np.log(m))
        rs = r[-self.w_short:]
        pos_var = float(np.sum(rs[rs > 0] ** 2))
        neg_var = float(np.sum(rs[rs < 0] ** 2))
        tot = pos_var + neg_var
        rsj = (pos_var - neg_var) / tot if tot > 1e-14 else 0.0
        rl = r[-self.w_long:]
        skew = 0.0
        if rl.size >= 20:
            c = rl - rl.mean()
            m2 = float(np.mean(c * c))
            if m2 > 1e-16:
                m3 = float(np.mean(c * c * c))
                skew = m3 / (m2 ** 1.5)
        skew = max(-3.0, min(3.0, skew)) / 3.0
        return 0.65 * rsj + 0.35 * skew

    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            mid = float(obs.get("mid", 0.0) or 0.0)
            best_bid = float(obs.get("best_bid", 0.0) or 0.0)
            best_ask = float(obs.get("best_ask", 0.0) or 0.0)
            pos = int(obs.get("position", 0) or 0)

            if self.last_pos is not None and pos == self.last_pos:
                self.idle += 1
            else:
                self.idle = 0
            self.last_pos = pos

            if not (mid > 0 and math.isfinite(mid)):
                return orders
            self.mids.append(mid)
            if len(self.mids) > 400:
                self.mids = self.mids[-400:]

            f = self._features()
            if f is None:
                return orders
            if not math.isfinite(f):
                f = 0.0
            self.sig_ema = (1 - self.alpha) * self.sig_ema + self.alpha * f

            target = -int(round(self.max_pos * math.tanh(self.gain * self.sig_ema)))
            target = max(-self.max_pos, min(self.max_pos, target))
            diff = target - pos

            if diff == 0:
                if self.idle >= 2:
                    # Keep active: small nudge toward the side the signal favors, else toward flat.
                    d = -1 if self.sig_ema > 0 else 1
                    if abs(pos + d) > self.max_pos:
                        d = -d
                    orders.append({"side": "buy" if d > 0 else "sell",
                                   "type": "market", "qty": 1})
                return orders

            side = "buy" if diff > 0 else "sell"
            ad = abs(diff)

            if ad >= 3 or self.idle >= 2:
                qty = min(self.max_qty, max(1, ad if ad >= 3 else 1))
                orders.append({"side": side, "type": "market", "qty": int(qty)})
                rem = ad - qty
                if rem > 0 and len(orders) < self.max_orders and best_bid > 0 and best_ask > 0:
                    px = best_bid if side == "buy" else best_ask
                    orders.append({"side": side, "type": "limit",
                                   "price": round(px, 2),
                                   "qty": int(min(self.max_qty, rem))})
            else:
                if best_bid > 0 and best_ask > 0:
                    spread = best_ask - best_bid
                    if side == "buy":
                        px = best_bid + self.tick if spread > 1.5 * self.tick else best_bid
                    else:
                        px = best_ask - self.tick if spread > 1.5 * self.tick else best_ask
                    orders.append({"side": side, "type": "limit",
                                   "price": round(px, 2), "qty": int(ad)})
                else:
                    orders.append({"side": side, "type": "market", "qty": int(ad)})
        except Exception:
            return []
        return orders[: self.max_orders]
