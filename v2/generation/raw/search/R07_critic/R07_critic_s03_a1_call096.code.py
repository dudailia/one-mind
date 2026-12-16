# Strategy: Adaptive autocorrelation trader that learns online, at several horizons, whether FLSH's recent price moves tend to continue or reverse (EW regression of future on past returns), sizes a target position from the R²-weighted forecast, chases it with market orders and works passive skewed quotes at the touch to keep trading every few steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.ts = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.hist_cap = 120
        self.horizons = [1, 3, 8, 20]
        self.alpha = 0.03
        self.sxx = {h: 1e-8 for h in self.horizons}
        self.sxy = {h: 0.0 for h in self.horizons}
        self.syy = {h: 1e-8 for h in self.horizons}
        self.var = None
        self.last_pos = 0
        self.idle = 0
        self.gain = 5.0
        self.score_s = 0.0

    def _rp(self, p):
        return round(round(p / self.ts) * self.ts, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        pos = int(obs.get("position", 0))
        bb = float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(obs.get("best_ask", 0.0) or 0.0)
        mid = obs.get("mid", None)
        if mid is None or not math.isfinite(mid) or mid <= 0:
            if bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            elif self.mids:
                mid = self.mids[-1]
            else:
                return []
        mid = float(mid)

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        self.mids.append(mid)
        if len(self.mids) > self.hist_cap:
            self.mids = self.mids[-self.hist_cap:]
        m = self.mids
        n = len(m)

        # volatility of one-step mid changes
        if n >= 2:
            r = m[-1] - m[-2]
            if self.var is None:
                self.var = max(r * r, (self.ts * 0.5) ** 2)
            else:
                self.var = 0.97 * self.var + 0.03 * r * r
        sigma = math.sqrt(self.var) if self.var else self.ts
        sigma = max(sigma, self.ts * 0.25)

        # online multi-horizon autocorrelation regression
        a = self.alpha
        num = 0.0
        den = 0.0
        for h in self.horizons:
            if n > 2 * h:
                x = m[-1 - h] - m[-1 - 2 * h]
                y = m[-1] - m[-1 - h]
                self.sxx[h] = (1 - a) * self.sxx[h] + a * x * x
                self.sxy[h] = (1 - a) * self.sxy[h] + a * x * y
                self.syy[h] = (1 - a) * self.syy[h] + a * y * y
                beta = self.sxy[h] / (self.sxx[h] + 1e-12)
                beta = max(-1.0, min(1.0, beta))
                r2 = (self.sxy[h] ** 2) / (self.sxx[h] * self.syy[h] + 1e-12)
                r2 = max(0.0, min(1.0, r2))
                cur = m[-1] - m[-1 - h]
                pred_norm = beta * cur / (sigma * math.sqrt(h))
                w = r2 + 0.02
                num += w * pred_norm
                den += w
        score = num / den if den > 0 else 0.0
        if not math.isfinite(score):
            score = 0.0
        self.score_s = 0.6 * self.score_s + 0.4 * score

        # tape confirmation: recent signed flow nudges the forecast in the learned direction
        tv = obs.get("trade_volumes", []) or []
        if len(tv) >= 5:
            recent = np.asarray(tv[-15:], dtype=float)
            tot = np.sum(np.abs(recent))
            flow = float(np.sum(recent) / tot) if tot > 0 else 0.0
            b1 = self.sxy[1] / (self.sxx[1] + 1e-12)
            b1 = max(-1.0, min(1.0, b1))
            self.score_s += 0.15 * flow * (1.0 if b1 >= 0 else -1.0)

        if n < 25:
            target = 0
        else:
            target = int(round(self.maxp * math.tanh(self.gain * self.score_s)))
        target = max(-self.maxp, min(self.maxp, target))

        orders = []
        diff = target - pos

        # aggressive execution toward target
        mq = 0
        if abs(diff) >= 4:
            mq = min(abs(diff), self.maxq)
        elif diff != 0 and self.idle >= 2:
            mq = abs(diff)
        if mq > 0:
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(mq)})
            diff -= mq if diff > 0 else -mq
        elif self.idle >= 3:
            # activity keeper: small nudge in forecast direction, or toward flat at limits
            if abs(pos) >= self.maxp - 1:
                d = -1 if pos > 0 else 1
            elif self.score_s != 0:
                d = 1 if self.score_s > 0 else -1
            else:
                d = -1 if pos > 0 else 1
            orders.append({"side": "buy" if d > 0 else "sell", "type": "market", "qty": 1})

        # passive skewed quotes at/inside the touch
        if bb > 0 and ba > 0 and ba > bb:
            spread = ba - bb
            if spread > 2.5 * self.ts:
                bid_px = bb + self.ts
                ask_px = ba - self.ts
            else:
                bid_px = bb
                ask_px = ba
            skew = diff / 10.0
            bid_q = int(max(0, min(self.maxq, round(3 + skew))))
            ask_q = int(max(0, min(self.maxq, round(3 - skew))))
            if pos + bid_q > self.maxp:
                bid_q = max(0, self.maxp - pos)
            if pos - ask_q < -self.maxp:
                ask_q = max(0, self.maxp + pos)
            bid_px = self._rp(bid_px)
            ask_px = self._rp(ask_px)
            if ask_px <= bid_px:
                ask_px = self._rp(bid_px + self.ts)
            if bid_q > 0 and len(orders) < self.maxo:
                orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": bid_q})
            if ask_q > 0 and len(orders) < self.maxo:
                orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": ask_q})

        return orders[: self.maxo]
