# Strategy: Uses the variance ratio of mid-price changes (8-step vs 1-step variance over the last ~120 steps, measured against its own slow norm) to decide whether to follow or fade the last 8 steps of mid movement, so it chases moves when the market is trending more than usual and fades them when it is mean-reverting more than usual, holding positions for roughly 8-20 steps and resizing every step toward the target.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.hist_cap = 200
        self.vr_window = 120
        self.lag = 8
        self.min_hist = 40
        self.vr_mean = None
        self.vr_alpha = 0.01
        self.target_s = 0.0
        self.smooth = 0.25

    def on_tick(self, obs: dict) -> list:
        try:
            best_bid = float(obs.get("best_bid", 0.0) or 0.0)
            best_ask = float(obs.get("best_ask", 0.0) or 0.0)
            pos = int(obs.get("position", 0))
            if not (best_bid > 0 and best_ask > 0 and best_ask >= best_bid):
                return []
            mid = obs.get("mid", None)
            try:
                mid = float(mid)
            except Exception:
                mid = 0.5 * (best_bid + best_ask)
            if not (mid > 0) or mid != mid:
                mid = 0.5 * (best_bid + best_ask)

            self.mids.append(mid)
            if len(self.mids) > self.hist_cap:
                self.mids = self.mids[-self.hist_cap:]
            if len(self.mids) < self.min_hist:
                return []

            m = np.asarray(self.mids[-(self.vr_window + 1):], dtype=float)
            L = self.lag
            r1 = np.diff(m)
            var1 = float(np.var(r1))
            if var1 <= 1e-12:
                var1 = (0.5 * self.tick) ** 2
            rL = m[L:] - m[:-L]
            varL = float(np.var(rL)) if len(rL) > 2 else L * var1
            vr = varL / (L * var1)
            vr = max(0.0, min(4.0, vr))

            if self.vr_mean is None:
                self.vr_mean = vr
            regime_dev = vr - self.vr_mean
            self.vr_mean += self.vr_alpha * (vr - self.vr_mean)

            # +1: trending more than usual -> follow; -1: reverting more than usual -> fade
            regime = math.tanh(regime_dev / 0.12)

            sd1 = math.sqrt(var1)
            mom = (m[-1] - m[-1 - L]) / (sd1 * math.sqrt(L) + 1e-12)
            mom_sig = math.tanh(mom / 1.0)

            raw = regime * mom_sig * self.max_pos
            self.target_s += self.smooth * (raw - self.target_s)
            target = int(round(max(-self.max_pos, min(self.max_pos, self.target_s))))

            diff = target - pos
            if diff == 0:
                return []

            qty = min(abs(diff), self.max_qty)
            if diff > 0:
                price = best_ask if abs(diff) >= 2 else best_bid
                return [{"side": "buy", "type": "limit", "price": round(price, 2), "qty": int(qty)}]
            else:
                price = best_bid if abs(diff) >= 2 else best_ask
                return [{"side": "sell", "type": "limit", "price": round(price, 2), "qty": int(qty)}]
        except Exception:
            return []
