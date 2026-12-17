# Strategy: Clock-seasonality trader that learns, via forgetting-factor recursive least squares, whether the absolute session step number (sin/cos phases at several incommensurate periods) predicts the next 10-step volatility-normalized mid return after controlling for trend and short-term reversal, and steps its position toward the purely clock-driven forecast with a mix of passive touch quotes and small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.periods = [17.0, 41.0, 97.0, 199.0, 433.0]
        self.n_seas = 2 * len(self.periods)
        self.n = 1 + self.n_seas + 3
        self.H = 10
        self.lam = 0.997
        self.P = np.eye(self.n) * 50.0
        self.w = np.zeros(self.n)
        self.n_updates = 0

        self.feats = {}
        self.mids = {}
        self.mid_hist = []
        self.prev_mid = None
        self.var = None
        self.ema_f = None
        self.ema_s = None
        self.pred_var = 1e-4

        self.last_pos = 0
        self.idle = 0

    def _round_px(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _features(self, step, mid, sd):
        x = np.zeros(self.n)
        x[0] = 1.0
        for i, per in enumerate(self.periods):
            ang = 2.0 * math.pi * step / per
            x[1 + 2 * i] = math.sin(ang)
            x[2 + 2 * i] = math.cos(ang)
        base = 1 + self.n_seas
        trend = (self.ema_f - self.ema_s) / (sd * math.sqrt(30.0))
        x[base] = max(-5.0, min(5.0, trend))
        h = self.mid_hist
        r5 = (mid - h[-6]) / (sd * math.sqrt(5.0)) if len(h) >= 6 else 0.0
        x[base + 1] = max(-5.0, min(5.0, r5))
        r1 = (mid - h[-2]) / sd if len(h) >= 2 else 0.0
        x[base + 2] = max(-5.0, min(5.0, r1))
        return x

    def _rls(self, x, y):
        Px = self.P @ x
        denom = self.lam + float(x @ Px)
        if denom <= 1e-12:
            return
        k = Px / denom
        err = y - float(self.w @ x)
        self.w = self.w + k * err
        self.P = (self.P - np.outer(k, Px)) / self.lam
        self.P = 0.5 * (self.P + self.P.T)
        tr = float(np.trace(self.P))
        if not np.isfinite(tr) or tr > 1e5 or not np.all(np.isfinite(self.w)):
            self.P = np.eye(self.n) * 50.0
            if not np.all(np.isfinite(self.w)):
                self.w = np.zeros(self.n)
        self.n_updates += 1

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)
        mid = obs.get("mid", None)
        try:
            mid = float(mid)
        except Exception:
            mid = float("nan")
        if not np.isfinite(mid) or mid <= 0:
            if best_bid > 0 and best_ask > 0:
                mid = 0.5 * (best_bid + best_ask)
            else:
                return []
        pos = int(obs.get("position", 0))
        spread = float(obs.get("spread", 0.0) or 0.0)
        if not np.isfinite(spread) or spread <= 0:
            spread = self.tick

        # volatility
        if self.prev_mid is not None:
            r = mid - self.prev_mid
            if self.var is None:
                self.var = max(r * r, (0.5 * spread) ** 2)
            else:
                self.var = 0.97 * self.var + 0.03 * r * r
        elif self.var is None:
            self.var = (0.5 * spread) ** 2
        self.prev_mid = mid
        sd = max(math.sqrt(max(self.var, 0.0)), 0.5 * self.tick)

        # EMAs
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        else:
            self.ema_f += (mid - self.ema_f) * (2.0 / 11.0)
            self.ema_s += (mid - self.ema_s) * (2.0 / 61.0)

        self.mid_hist.append(mid)
        if len(self.mid_hist) > 50:
            self.mid_hist = self.mid_hist[-50:]

        x = self._features(step, mid, sd)
        self.feats[step] = x
        self.mids[step] = mid

        old = step - self.H
        if old in self.feats and old in self.mids:
            y = (mid - self.mids[old]) / (sd * math.sqrt(self.H))
            y = max(-4.0, min(4.0, y))
            self._rls(self.feats[old], y)
        for key in [s for s in self.feats if s < step - self.H - 5]:
            self.feats.pop(key, None)
            self.mids.pop(key, None)

        # clock-only forecast (exclude intercept and control features)
        pred = float(self.w[1:1 + self.n_seas] @ x[1:1 + self.n_seas])
        if not np.isfinite(pred):
            pred = 0.0
        self.pred_var = 0.99 * self.pred_var + 0.01 * pred * pred
        z = pred / math.sqrt(max(self.pred_var, 1e-8))
        warm = min(1.0, self.n_updates / 150.0)
        target = int(round(80.0 * math.tanh(z / 1.5) * warm))
        target = max(-self.max_pos, min(self.max_pos, target))

        # idle tracking
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        orders = []
        delta = target - pos

        if abs(delta) >= 4:
            q = min(abs(delta), self.max_qty)
            orders.append({"side": "buy" if delta > 0 else "sell", "type": "market", "qty": int(q)})
        else:
            if best_bid > 0 and best_ask > 0 and best_ask > best_bid:
                qb = int(max(1, min(self.max_qty, 3 + delta)))
                qs = int(max(1, min(self.max_qty, 3 - delta)))
                if pos + qb <= self.max_pos:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._round_px(best_bid), "qty": qb})
                if pos - qs >= -self.max_pos:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._round_px(best_ask), "qty": qs})
            if self.idle >= 2:
                if delta != 0:
                    d = 1 if delta > 0 else -1
                elif pos != 0:
                    d = -1 if pos > 0 else 1
                elif z != 0:
                    d = 1 if z > 0 else -1
                else:
                    d = 1 if np.random.rand() < 0.5 else -1
                if abs(pos + 2 * d) <= self.max_pos:
                    orders.append({"side": "buy" if d > 0 else "sell", "type": "market", "qty": 2})

        return orders[: self.max_orders]
