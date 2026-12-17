# Strategy: Spread-regime conditional flow-informativeness learner that detects newly printed trades, learns online (decayed, drift-neutral, shrunk to a pooled estimate) how predictive short-memory signed aggressor flow is of the 8-step forward mid move separately in tight, normal and wide spread regimes, and steers inventory with market orders only toward the learned regime-specific forecast (following flow where it proves informed, fading it where it proves noise).
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.H = 8
        self.cap = int(0.8 * self.max_pos)
        self.prev_trades = None
        self.prev_mid = None
        self.var = None
        self.abs_flow = 1.0
        self.x = 0.0
        self.sp_avg = None
        self.pending = []
        self.Sxy = [0.0, 0.0, 0.0]
        self.Sxx = [0.0, 0.0, 0.0]
        self.Sxy_all = 0.0
        self.Sxx_all = 0.0
        self.n_res = 0
        self.drift_n = 0.0
        self.pvar = None
        self.target = 0.0
        self.idle = 0
        self.flip = 1

    def _new_trades(self, tp, tv):
        cur = list(zip(tp, tv))
        prev = self.prev_trades
        self.prev_trades = cur
        if prev is None:
            return []
        n = len(prev)
        m = len(cur)
        for s in range(n + 1):
            k = n - s
            if k > m:
                continue
            if k == 0:
                return cur
            if prev[s:] == cur[:k]:
                return cur[k:]
        return cur

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if bb is None and bids:
            bb = bids[0][0]
        if ba is None and asks:
            ba = asks[0][0]
        mid = obs.get("mid")
        if mid is None or not np.isfinite(mid):
            if bb is None or ba is None:
                return []
            mid = 0.5 * (bb + ba)
        mid = float(mid)
        H = self.H

        # volatility
        if self.prev_mid is not None:
            r = mid - self.prev_mid
            self.var = r * r if self.var is None else 0.97 * self.var + 0.03 * r * r
        self.prev_mid = mid
        sigma = math.sqrt(self.var) if self.var is not None else self.tick
        sigma = max(sigma, 0.5 * self.tick)

        # spread regime
        spread = obs.get("spread")
        if spread is None or not np.isfinite(spread):
            spread = (ba - bb) if (bb is not None and ba is not None) else self.tick
        spread = max(float(spread), self.tick)
        self.sp_avg = spread if self.sp_avg is None else 0.98 * self.sp_avg + 0.02 * spread
        ratio = spread / max(self.sp_avg, 1e-9)
        if ratio < 0.85:
            b = 0
        elif ratio > 1.2:
            b = 2
        else:
            b = 1

        # signed aggressor flow from newly printed trades
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        mlen = min(len(tp), len(tv))
        new = self._new_trades(list(tp[-mlen:]) if mlen else [], list(tv[-mlen:]) if mlen else [])
        f_raw = 0.0
        for _, v in new:
            f_raw += float(v)
        self.abs_flow = 0.95 * self.abs_flow + 0.05 * abs(f_raw)
        fn = f_raw / (self.abs_flow + 1e-9)
        fn = max(-5.0, min(5.0, fn))
        self.x = 0.7 * self.x + 0.3 * fn

        # resolve forward markouts
        if self.pending:
            keep = []
            for item in self.pending:
                due, bk, xv, m0, sg = item
                if due <= step:
                    rr = (mid - m0) / (sg * math.sqrt(H))
                    rr = max(-4.0, min(4.0, rr))
                    self.drift_n = 0.99 * self.drift_n + 0.01 * rr
                    rr -= self.drift_n
                    d = 0.995
                    self.Sxy[bk] = d * self.Sxy[bk] + xv * rr
                    self.Sxx[bk] = d * self.Sxx[bk] + xv * xv
                    self.Sxy_all = d * self.Sxy_all + xv * rr
                    self.Sxx_all = d * self.Sxx_all + xv * xv
                    self.n_res += 1
                else:
                    keep.append(item)
            self.pending = keep
        self.pending.append((step + H, b, self.x, mid, sigma))
        if len(self.pending) > 64:
            self.pending = self.pending[-64:]

        # regime-specific forecast
        beta_pool = self.Sxy_all / (self.Sxx_all + 10.0)
        k = 20.0
        beta = (self.Sxy[b] + k * beta_pool) / (self.Sxx[b] + k)
        pred = beta * self.x
        self.pvar = pred * pred if self.pvar is None else 0.97 * self.pvar + 0.03 * pred * pred
        if self.n_res >= 30 and self.pvar is not None and self.pvar > 1e-14:
            z = pred / math.sqrt(self.pvar)
        else:
            z = 0.0
        z = max(-3.0, min(3.0, z))
        raw = self.cap * math.tanh(0.8 * z)
        self.target = 0.8 * self.target + 0.2 * raw
        self.target = max(-self.cap, min(self.cap, self.target))

        orders = []
        diff = int(round(self.target)) - pos
        if abs(diff) >= 1:
            q = min(abs(diff), self.max_q)
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)})
            self.idle = 0
        else:
            self.idle += 1
            if self.idle >= 2:
                if pred > 0:
                    d = 1
                elif pred < 0:
                    d = -1
                else:
                    d = self.flip
                    self.flip = -self.flip
                if abs(pos + d) > self.cap:
                    d = -d
                orders.append({"side": "buy" if d > 0 else "sell", "type": "market", "qty": 1})
                self.idle = 0
        return orders
