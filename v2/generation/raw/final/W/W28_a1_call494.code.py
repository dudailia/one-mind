# Strategy: Granger lead-lag trader that learns online (recursive least squares) how lagged changes in the recent trade-VWAP and the VWAP-minus-mid gap predict the next 4-step mid return beyond what the mid's own lags explain, and trades only that cross-predictive component toward a continuous target position.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.H = 4
        self.lam = 0.995
        self.n = 7
        self.P = np.eye(self.n) * 10.0
        self.w = np.zeros(self.n)
        self.w[6] = 0.2  # mild prior: mid drifts toward trade VWAP
        self.pending = []
        self.prev_mid = None
        self.prev_vwap = None
        self.dm_hist = [0.0, 0.0, 0.0]
        self.dv_hist = [0.0, 0.0, 0.0]
        self.var = None
        self.sig_var = 1e-4
        self.last_pos = 0
        self.idle = 0

    def _mid(self, obs):
        m = obs.get("mid")
        try:
            m = float(m)
        except Exception:
            m = float("nan")
        if not math.isfinite(m) or m <= 0:
            bb = obs.get("best_bid")
            ba = obs.get("best_ask")
            try:
                m = 0.5 * (float(bb) + float(ba))
            except Exception:
                m = self.prev_mid if self.prev_mid is not None else 100.0
            if not math.isfinite(m) or m <= 0:
                m = self.prev_mid if self.prev_mid is not None else 100.0
        return m

    def _vwap(self, obs, mid):
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        k = min(len(tp), len(tv))
        if k == 0:
            return mid
        p = np.asarray(tp[-k:], dtype=float)[-20:]
        v = np.abs(np.asarray(tv[-k:], dtype=float))[-20:]
        s = v.sum()
        if s <= 0 or not np.all(np.isfinite(p)):
            return mid
        return float((p * v).sum() / s)

    def _rls(self, x, y):
        Px = self.P @ x
        den = self.lam + float(x @ Px)
        if den <= 1e-9:
            return
        k = Px / den
        err = y - float(self.w @ x)
        self.w = self.w + k * err
        self.P = (self.P - np.outer(k, Px)) / self.lam
        tr = float(np.trace(self.P))
        if not math.isfinite(tr) or tr > 1e4:
            self.P = np.eye(self.n) * 10.0
        if not np.all(np.isfinite(self.w)):
            self.w = np.zeros(self.n)
        self.w = np.clip(self.w, -5.0, 5.0)

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        mid = self._mid(obs)
        vwap = self._vwap(obs, mid)

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        if self.prev_mid is None:
            self.prev_mid = mid
            self.prev_vwap = vwap
            self.var = (2.0 * self.tick) ** 2
            return []

        dm = mid - self.prev_mid
        dv = vwap - self.prev_vwap
        self.prev_mid = mid
        self.prev_vwap = vwap

        self.var = 0.97 * self.var + 0.03 * dm * dm
        s = math.sqrt(self.var) + 0.5 * self.tick

        self.dm_hist = [dm] + self.dm_hist[:2]
        self.dv_hist = [dv] + self.dv_hist[:2]
        gap = vwap - mid

        x = np.array(self.dv_hist + self.dm_hist + [gap], dtype=float) / s
        x = np.clip(x, -6.0, 6.0)

        self.pending.append((step, x, mid))
        while self.pending and self.pending[0][0] <= step - self.H:
            _, x0, m0 = self.pending.pop(0)
            y = max(-8.0, min(8.0, (mid - m0) / s))
            self._rls(x0, y)
        if len(self.pending) > 50:
            self.pending = self.pending[-50:]

        idx = [0, 1, 2, 6]
        sig = float(self.w[idx] @ x[idx])
        if not math.isfinite(sig):
            sig = 0.0
        self.sig_var = 0.98 * self.sig_var + 0.02 * sig * sig
        z = sig / math.sqrt(self.sig_var + 1e-12)
        z = max(-3.0, min(3.0, z))

        target = int(round(z * 35.0))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        orders = []
        if abs(diff) >= 2:
            side = "buy" if diff > 0 else "sell"
            rem = abs(diff)
            n = 0
            while rem > 0 and n < min(2, self.max_orders):
                q = min(rem, self.max_qty)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                rem -= q
                n += 1
        elif self.idle >= 2:
            d = diff if diff != 0 else (1 if z > 0 else -1)
            if pos >= self.max_pos:
                d = -1
            elif pos <= -self.max_pos:
                d = 1
            side = "buy" if d > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": 1})
        return orders
