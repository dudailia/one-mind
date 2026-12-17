# Strategy: Adaptive serial-correlation trader that estimates, online, the sign and strength of the autocorrelation of medium-horizon (6-step) mid-price returns and goes with the latest 6-step move when returns have been trending or against it when they have been reverting, executing via passive inside-spread quotes with market orders for large gaps or after idle spells.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.h = 6
        self.alpha = 0.03
        self.mids = []
        self.rets = []
        self.cov = 0.0
        self.var = 1e-8
        self.n_upd = 0
        self.last_pos = None
        self.idle = 0
        self.last_mid = None
        self.noise = 0.0

    def _clip_qty(self, q):
        return int(max(0, min(self.max_qty, q)))

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        pos = int(obs.get("position", 0))
        mid = obs.get("mid", None)
        bb = obs.get("best_bid", None)
        ba = obs.get("best_ask", None)
        if mid is None or not np.isfinite(mid) or mid <= 0:
            mid = self.last_mid
        if mid is None:
            return []
        self.last_mid = mid

        # idle tracking
        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-200:]

        h = self.h
        z = 0.0
        rho = 0.0
        if len(self.mids) > h:
            r = math.log(self.mids[-1] / self.mids[-1 - h])
            self.rets.append(r)
            if len(self.rets) > 200:
                self.rets = self.rets[-200:]
            self.var = (1 - self.alpha) * self.var + self.alpha * r * r
            if len(self.rets) > h:
                r_lag = self.rets[-1 - h]
                self.cov = (1 - self.alpha) * self.cov + self.alpha * r * r_lag
                self.n_upd += 1
            sd = math.sqrt(max(self.var, 1e-12))
            rho = max(-1.0, min(1.0, self.cov / max(self.var, 1e-12)))
            z = max(-3.0, min(3.0, r / sd))

        # small slowly-varying noise component keeps the book of positions moving
        self.noise = 0.9 * self.noise + 0.1 * np.random.randn()

        if self.n_upd < 15:
            target = int(round(15 * self.noise))
        else:
            # shrink rho toward zero when weak, amplify when clear
            sig = rho * z
            target = int(round(self.max_pos * math.tanh(3.0 * sig) + 8 * self.noise))
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        orders = []

        have_book = (bb is not None and ba is not None and bb > 0 and ba > 0 and ba > bb)
        spread = (ba - bb) if have_book else 0.0

        def mkt(side, q):
            q = self._clip_qty(q)
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": q})

        def lim(side, price, q):
            q = self._clip_qty(q)
            if q > 0 and price > 0:
                orders.append({"side": side, "type": "limit",
                               "price": round(price / self.tick) * self.tick, "qty": q})

        side = "buy" if diff > 0 else "sell"
        ad = abs(diff)

        if ad >= 25 or (self.idle >= 3 and ad >= 1):
            mkt(side, min(ad, self.max_qty) if ad >= 25 else min(ad, 4))
            rest = ad - min(ad, self.max_qty)
            if rest > 0 and have_book:
                px = bb + self.tick if side == "buy" else ba - self.tick
                if spread < 2 * self.tick - 1e-9:
                    px = bb if side == "buy" else ba
                lim(side, px, rest)
        elif ad >= 2:
            if have_book:
                if spread >= 2 * self.tick - 1e-9:
                    px = bb + self.tick if side == "buy" else ba - self.tick
                else:
                    px = bb if side == "buy" else ba
                lim(side, px, ad)
            else:
                mkt(side, min(ad, 3))
        elif self.idle >= 3:
            # nothing to do toward target: nudge with a tiny random trade within bounds
            s = "buy" if (pos < 0 or (pos == 0 and np.random.rand() < 0.5)) else "sell"
            mkt(s, 1)

        # light passive quote on the opposite side to earn spread on small size when near target
        if have_book and ad < 10 and len(orders) < self.max_orders:
            opp = "sell" if side == "buy" else "buy"
            if (opp == "buy" and pos < self.max_pos - 5) or (opp == "sell" and pos > -self.max_pos + 5):
                px = bb if opp == "buy" else ba
                lim(opp, px, 2)

        return orders[: self.max_orders]
