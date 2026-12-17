# Strategy: Follows the price-spacing asymmetry of the top-5 order book (how far apart the quoted price levels sit on the ask side versus the bid side, after regressing out the bid/ask resting-quantity imbalance), buying when the ask side is sparser and selling when the bid side is sparser, and holding positions for roughly 5-20 steps while resizing toward that target.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # running moments for regressing gap asymmetry on quantity imbalance
        self.a_mom = 2.0 / (150 + 1)
        self.mG = 0.0
        self.mQ = 0.0
        self.vQ = 1e-3
        self.cGQ = 0.0
        # running scale of the residual
        self.vR = 1e-2
        # smoothing of the residual signal
        self.a_sig = 2.0 / (8 + 1)
        self.sig = 0.0
        self.n = 0

    def _gap(self, levels, side):
        if levels is None or len(levels) < 2:
            return None
        p0 = float(levels[0][0])
        pl = float(levels[-1][0])
        span = (p0 - pl) if side == "bid" else (pl - p0)
        span = max(span, self.tick * (len(levels) - 1))
        return span / (len(levels) - 1)

    def on_tick(self, obs: dict) -> list:
        try:
            bids = obs.get("bids") or []
            asks = obs.get("asks") or []
            pos = int(obs.get("position", 0))

            gb = self._gap(bids, "bid")
            ga = self._gap(asks, "ask")
            if gb is None or ga is None:
                G = 0.0
                Q = 0.0
            else:
                # positive G: ask side sparser (price levels farther apart) -> easier to move up
                G = math.log(ga / gb)
                qb = sum(float(q) for _, q in bids) + 1.0
                qa = sum(float(q) for _, q in asks) + 1.0
                Q = math.log(qb / qa)

            a = self.a_mom
            self.n += 1
            if self.n == 1:
                self.mG, self.mQ = G, Q
            else:
                dG = G - self.mG
                dQ = Q - self.mQ
                self.mG += a * dG
                self.mQ += a * dQ
                self.vQ = (1 - a) * (self.vQ + a * dQ * dQ)
                self.cGQ = (1 - a) * (self.cGQ + a * dG * dQ)

            beta = self.cGQ / max(self.vQ, 1e-6)
            beta = max(-5.0, min(5.0, beta))
            R = (G - self.mG) - beta * (Q - self.mQ)
            self.vR = (1 - a) * self.vR + a * R * R
            z = R / math.sqrt(max(self.vR, 1e-8))
            z = max(-4.0, min(4.0, z))

            self.sig += self.a_sig * (z - self.sig)

            if self.n < 20:
                return []

            target = int(round(max(-1.0, min(1.0, self.sig / 1.5)) * self.max_pos))
            diff = target - pos
            if abs(diff) < 3:
                return []

            orders = []
            side = "buy" if diff > 0 else "sell"
            remaining = abs(diff)
            best_bid = float(obs.get("best_bid", 0.0))
            best_ask = float(obs.get("best_ask", 0.0))

            if remaining >= 6 or best_bid <= 0 or best_ask <= 0:
                while remaining > 0 and len(orders) < self.max_orders:
                    q = min(self.max_qty, remaining)
                    orders.append({"side": side, "type": "market", "qty": int(q)})
                    remaining -= q
            else:
                # small adjustment: passive-ish limit at the touch on our side's opposite to save spread
                price = best_bid if side == "buy" else best_ask
                if obs.get("spread", 0.0) > 1.5 * self.tick:
                    price = price + self.tick if side == "buy" else price - self.tick
                orders.append({"side": side, "type": "limit",
                               "price": round(price, 2), "qty": int(remaining)})
            return orders
        except Exception:
            return []
