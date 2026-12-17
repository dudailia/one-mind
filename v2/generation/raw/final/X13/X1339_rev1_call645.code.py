# Strategy: Trade-VWAP anchoring trader that measures how far the mid has drifted from the volume-weighted price of the last 50 prints, strips out the part explained by the recent 12-step move via a decayed online regression (so it is orthogonal to breakouts and momentum), and fades the remaining stale displacement by stepping inventory toward a smoothed tanh target with small market orders plus skewed passive quotes.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.lm_hist = []
        self.var_r = 1e-8
        self.n = 0

        # decayed regression moments: gap g on recent return r
        self.s_gr = 0.0
        self.s_rr = 1e-6
        self.res_var = 1.0
        self.res_mean = 0.0

        self.target_s = 0.0
        self.idle = 0
        self.ret_lag = 12

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _vwap(self, obs, fallback):
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        m = min(len(tp), len(tv))
        if m < 3:
            return fallback
        p = np.asarray(tp[-m:], dtype=float)
        v = np.abs(np.asarray(tv[-m:], dtype=float))
        ok = np.isfinite(p) & np.isfinite(v) & (p > 0)
        p, v = p[ok], v[ok]
        sv = float(v.sum())
        if sv <= 0 or len(p) < 3:
            return fallback
        return float((p * v).sum() / sv)

    def _run(self, obs):
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if mid is None or not (mid > 0) or math.isnan(mid):
            if bb and ba and bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            else:
                return []
        pos = int(obs.get("position", 0))
        lm = math.log(mid)
        self.n += 1

        if self.lm_hist:
            r1 = lm - self.lm_hist[-1]
            a = 0.03 if self.n > 40 else 0.25
            self.var_r = (1 - a) * self.var_r + a * r1 * r1
        self.lm_hist.append(lm)
        if len(self.lm_hist) > 40:
            self.lm_hist.pop(0)

        sig = math.sqrt(max(self.var_r, 1e-12))

        vw = self._vwap(obs, mid)
        g = (lm - math.log(vw)) / (sig * math.sqrt(10.0))
        g = max(-6.0, min(6.0, g))

        s = 0.0
        if len(self.lm_hist) > self.ret_lag:
            r = (lm - self.lm_hist[-1 - self.ret_lag]) / (sig * math.sqrt(self.ret_lag))
            r = max(-6.0, min(6.0, r))
            d = 0.985
            self.s_gr = d * self.s_gr + (1 - d) * g * r
            self.s_rr = d * self.s_rr + (1 - d) * r * r
            beta = self.s_gr / max(self.s_rr, 1e-6)
            beta = max(-3.0, min(3.0, beta))
            res = g - beta * r
            self.res_mean = 0.98 * self.res_mean + 0.02 * res
            dr = res - self.res_mean
            self.res_var = 0.98 * self.res_var + 0.02 * dr * dr
            z = dr / math.sqrt(max(self.res_var, 1e-6))
            z = max(-4.0, min(4.0, z))
            s = -z  # fade the stale displacement from trade VWAP

        raw_target = self.max_pos * math.tanh(s / 1.5)
        if self.n < 25:
            raw_target = 0.0
        self.target_s = 0.8 * self.target_s + 0.2 * raw_target
        target = int(round(max(-self.max_pos, min(self.max_pos, self.target_s))))

        orders = []
        diff = target - pos
        if abs(diff) >= 2:
            q = min(abs(diff), self.max_qty)
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)})
            self.idle = 0
        else:
            self.idle += 1
            if self.idle >= 2:
                if diff > 0 and pos < self.max_pos:
                    side = "buy"
                elif diff < 0 and pos > -self.max_pos:
                    side = "sell"
                elif s >= 0 and pos < self.max_pos:
                    side = "buy"
                elif s < 0 and pos > -self.max_pos:
                    side = "sell"
                else:
                    side = "sell" if pos > 0 else "buy"
                orders.append({"side": side, "type": "market", "qty": 1})
                self.idle = 0

        # passive quotes at the touch, sized toward the target
        if bb and ba and bb > 0 and ba > bb and len(orders) < self.max_orders - 1:
            gap_to_t = target - pos
            bq = 2 + (2 if gap_to_t > 0 else 0)
            aq = 2 + (2 if gap_to_t < 0 else 0)
            if pos + bq <= self.max_pos:
                orders.append({"side": "buy", "type": "limit", "price": round(bb, 2), "qty": int(bq)})
            if pos - aq >= -self.max_pos:
                orders.append({"side": "sell", "type": "limit", "price": round(ba, 2), "qty": int(aq)})

        return orders[: self.max_orders]
