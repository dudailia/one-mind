# Strategy: Trend-orthogonal Donchian-shape contrarian that measures where the mid sits inside its 80-step high/low channel, uses a rolling exponentially weighted regression to strip out everything explained by the fast/slow EMA spread, the 10-step return and the deviation from a 300-step mean, and fades only the unexplained channel extremity (scaled up when short-term volatility is compressed), working the position mostly with passive touch quotes and small market nudges.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.cap = 400
        self.chan_w = 80
        self.ema_f = None
        self.ema_s = None
        self.af = 2.0 / 11.0
        self.as_ = 2.0 / 61.0
        self.vol = None
        self.lam = 0.995
        self.k = 4
        self.A = np.eye(self.k) * 1e-3
        self.b = np.zeros(self.k)
        self.nobs = 0
        self.res_var = None
        self.z_s = 0.0
        self.last_pos = None
        self.idle = 0
        self.last_mid = None

    def _clip(self, x, lo, hi):
        return lo if x < lo else (hi if x > hi else x)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        mid = obs.get("mid", None)
        bb = obs.get("best_bid", None)
        ba = obs.get("best_ask", None)
        if mid is None or not isinstance(mid, (int, float)) or not math.isfinite(mid) or mid <= 0:
            if bb and ba and bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        mid = float(mid)
        prev_mid = self.last_mid
        self.last_mid = mid
        pos = int(obs.get("position", 0))

        if self.last_pos is None or pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # state updates
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        else:
            self.ema_f += self.af * (mid - self.ema_f)
            self.ema_s += self.as_ * (mid - self.ema_s)
        if prev_mid is not None:
            d = abs(mid - prev_mid)
            if self.vol is None:
                self.vol = max(d, self.tick)
            else:
                self.vol = 0.97 * self.vol + 0.03 * d
        vol = max(self.vol if self.vol is not None else self.tick, 0.25 * self.tick)

        self.mids.append(mid)
        if len(self.mids) > self.cap:
            self.mids = self.mids[-self.cap:]
        n = len(self.mids)
        if n < 12:
            return []

        arr = np.asarray(self.mids)
        W = min(self.chan_w, n)
        window = arr[-W:]
        hi = float(window.max())
        lo = float(window.min())
        rng = hi - lo
        p = (mid - lo) / rng - 0.5 if rng > self.tick else 0.0

        vscale = vol * 6.0
        trend = self._clip((self.ema_f - self.ema_s) / vscale, -5.0, 5.0)
        r10 = self._clip((mid - arr[-11]) / (vol * math.sqrt(10.0)), -6.0, 6.0)
        L = min(300, n)
        dev = self._clip((mid - float(arr[-L:].mean())) / (vol * 10.0), -6.0, 6.0)

        x = np.array([1.0, trend, r10, dev])

        # predictive residual using current coefficients
        try:
            beta = np.linalg.solve(self.A + np.eye(self.k) * 1e-2, self.b)
        except Exception:
            beta = np.zeros(self.k)
        resid = p - float(x @ beta)

        # update regression
        self.A = self.lam * self.A + np.outer(x, x)
        self.b = self.lam * self.b + x * p
        self.nobs += 1

        if self.res_var is None:
            self.res_var = max(resid * resid, 1e-4)
        else:
            self.res_var = 0.98 * self.res_var + 0.02 * resid * resid
        sd = math.sqrt(max(self.res_var, 1e-6))
        z = self._clip(resid / sd, -3.0, 3.0)
        self.z_s = 0.6 * self.z_s + 0.4 * z

        # volatility compression factor
        rets = np.diff(arr[-min(n, 300):])
        sd_s = float(np.std(rets[-20:])) if len(rets) > 5 else 0.0
        sd_l = float(np.std(rets)) if len(rets) > 5 else 0.0
        c = sd_s / sd_l if sd_l > 1e-12 else 1.0
        w = self._clip(1.6 - 0.6 * c, 0.6, 1.3)

        if self.nobs < 60:
            tgt = -p * 40.0
        else:
            tgt = -self.z_s * 35.0 * w

        tgt = self._clip(tgt, -self.max_pos, self.max_pos)
        tgt_i = int(round(tgt))
        diff = tgt_i - pos

        if bb is None or ba is None or not (bb > 0 and ba > 0) or ba <= bb:
            bb = mid - self.tick
            ba = mid + self.tick

        orders = []
        side = "buy" if diff > 0 else "sell"
        if abs(diff) >= 12:
            q = min(abs(diff) - 6, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            rem = abs(diff) - q
            if rem > 0:
                price = bb if diff > 0 else ba
                orders.append({"side": side, "type": "limit", "price": round(price, 2),
                               "qty": int(min(rem, self.max_qty))})
        elif diff != 0:
            if self.idle >= 2:
                orders.append({"side": side, "type": "market",
                               "qty": int(min(abs(diff), 3))})
            else:
                price = bb if diff > 0 else ba
                orders.append({"side": side, "type": "limit", "price": round(price, 2),
                               "qty": int(min(abs(diff), self.max_qty))})
        elif self.idle >= 2:
            dd = -1 if self.z_s > 0 else 1
            if pos + dd > self.max_pos or pos + dd < -self.max_pos:
                dd = -dd
            orders.append({"side": "buy" if dd > 0 else "sell", "type": "market", "qty": 1})

        return orders[: self.max_orders]
