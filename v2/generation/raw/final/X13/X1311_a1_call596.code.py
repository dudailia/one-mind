# Strategy: Quote-versus-print dislocation fader that measures how far the current mid has drifted from the size-weighted median of recent trade prints (ignoring trade signs and book depth), normalises that gap by its own running dispersion, and steps inventory toward a contrarian target that bets quotes will drift back toward where trading actually occurred.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.gap_var = 4.0          # running variance of gap (in ticks^2)
        self.gap_mean = 0.0         # slow running mean of gap, to remove bias
        self.z_smooth = 0.0
        self.var_alpha = 0.03
        self.mean_alpha = 0.01
        self.z_alpha = 0.35
        self.target_frac = 0.85
        self.last_target = 0

    def _weighted_median(self, prices, weights):
        order = np.argsort(prices)
        p = prices[order]
        w = weights[order]
        cw = np.cumsum(w)
        half = cw[-1] * 0.5
        idx = int(np.searchsorted(cw, half))
        idx = min(max(idx, 0), len(p) - 1)
        return float(p[idx])

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)
        pos = int(obs.get("position", 0) or 0)
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        if mid <= 0 or best_bid <= 0 or best_ask <= 0 or best_ask < best_bid:
            return []

        n = min(len(tp), len(tv))
        z = 0.0
        if n >= 5:
            prices = np.asarray(tp[-n:], dtype=float)
            vols = np.abs(np.asarray(tv[-n:], dtype=float))
            # recency weighting: newer prints count a bit more
            rec = np.linspace(0.5, 1.0, n)
            w = vols * rec + 1e-9
            anchor = self._weighted_median(prices, w)
            gap = (mid - anchor) / self.tick  # in ticks
            # update slow bias and dispersion
            self.gap_mean += self.mean_alpha * (gap - self.gap_mean)
            g = gap - self.gap_mean
            self.gap_var += self.var_alpha * (g * g - self.gap_var)
            sd = math.sqrt(max(self.gap_var, 0.25))
            z = g / sd
            z = max(-4.0, min(4.0, z))

        self.z_smooth += self.z_alpha * (z - self.z_smooth)

        # contrarian target: quotes above recent prints -> short, below -> long
        target = -self.target_frac * self.max_pos * math.tanh(self.z_smooth / 1.2)
        target = int(round(max(-self.max_pos, min(self.max_pos, target))))
        self.last_target = target

        orders = []
        diff = target - pos
        spread = best_ask - best_bid
        tick = self.tick

        # aggressive component: close part of the gap with a market order
        if abs(diff) >= 2:
            mq = int(min(self.max_qty, max(1, round(abs(diff) * 0.4))))
            side = "buy" if diff > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": mq})
            diff -= mq if diff > 0 else -mq

        # passive component: work the remainder (or a small probe) at/inside the touch
        improve = tick if spread > 2 * tick + 1e-9 else 0.0
        if diff > 0:
            q = int(min(self.max_qty, max(1, abs(diff))))
            px = round(best_bid + improve, 2)
            if pos + q <= self.max_pos:
                orders.append({"side": "buy", "type": "limit", "price": px, "qty": q})
        elif diff < 0:
            q = int(min(self.max_qty, max(1, abs(diff))))
            px = round(best_ask - improve, 2)
            if pos - q >= -self.max_pos:
                orders.append({"side": "sell", "type": "limit", "price": px, "qty": q})
        else:
            # on target: small two-sided probe quotes biased by the signal keep inventory moving
            qb = 2 if self.z_smooth < 0 else 1
            qa = 2 if self.z_smooth > 0 else 1
            if pos + qb <= self.max_pos:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(best_bid, 2), "qty": qb})
            if pos - qa >= -self.max_pos:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(best_ask, 2), "qty": qa})

        return orders[: self.max_orders]
