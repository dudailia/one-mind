# Strategy: Small-print contrarian that isolates the signed flow of unusually small trades, strips out (via online RLS) the part explained by total flow, recent returns and EMA trend, learns online how that residual predicts 15-step mid returns, and trades the resulting forecast with marketable and passive limit orders.
import math
import numpy as np


class _RLS:
    def __init__(self, n, lam=0.995, delta=10.0, theta0=None):
        self.n = n
        self.lam = lam
        self.theta = np.zeros(n) if theta0 is None else np.array(theta0, dtype=float)
        self.P = np.eye(n) * delta
        self.delta = delta

    def predict(self, x):
        return float(self.theta @ x)

    def update(self, x, y):
        Px = self.P @ x
        denom = self.lam + float(x @ Px)
        if denom <= 1e-12:
            return
        k = Px / denom
        err = y - float(self.theta @ x)
        self.theta = self.theta + k * err
        self.P = (self.P - np.outer(k, Px)) / self.lam
        tr = float(np.trace(self.P))
        if not np.isfinite(tr) or tr > 1e4 * self.n:
            self.P = np.eye(self.n) * self.delta
        if not np.all(np.isfinite(self.theta)):
            self.theta = np.zeros(self.n)


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_trades = []
        self.size_hist = []
        self.mids = []
        self.vol = None
        self.ema_f = None
        self.ema_s = None

        self.small_flow = 0.0
        self.total_flow = 0.0
        self.small_scale = 1.0
        self.total_scale = 1.0
        self.a_flow = 1.0 - math.exp(-math.log(2) / 12.0)

        self.H = 15
        self.resid_rls = _RLS(5, lam=0.997, delta=5.0)
        self.fc_rls = _RLS(1, lam=0.998, delta=2.0, theta0=[-0.25])
        self.e_hist = []
        self.e_var = 1.0
        self.pred_var = 1e-4

        self.last_pos = 0
        self.idle = 0

    def _new_trades(self, cur):
        prev = self.prev_trades
        n = len(cur)
        lp = len(prev)
        for new in range(0, n + 1):
            ov = n - new
            if ov == 0:
                return cur
            if ov <= lp and cur[:ov] == prev[lp - ov:]:
                return cur[ov:]
        return cur

    def _add(self, orders, side, price, qty):
        qty = int(min(qty, self.max_qty))
        if qty <= 0 or len(orders) >= self.max_orders:
            return
        tick = self.tick
        orders.append({"side": side, "type": "limit",
                       "price": round(round(price / tick) * tick, 2), "qty": qty})

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if bb is None or not np.isfinite(bb) or bb <= 0:
            bb = mid - tick
        if ba is None or not np.isfinite(ba) or ba <= 0:
            ba = mid + tick
        bb = float(bb)
        ba = float(ba)
        if mid <= 0:
            mid = 0.5 * (bb + ba)
        pos = int(obs.get("position", 0))

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # --- new trades ---
        tp = obs.get("trade_prices", []) or []
        tv = obs.get("trade_volumes", []) or []
        cur = list(zip([float(p) for p in tp], [float(v) for v in tv]))
        new = self._new_trades(cur) if (self.prev_trades or cur) else []
        self.prev_trades = cur

        if len(self.size_hist) >= 20:
            thr = float(np.percentile(np.array(self.size_hist), 40))
        else:
            thr = float("inf")
        small_step = 0.0
        total_step = 0.0
        for _, v in new:
            s = abs(v)
            total_step += v
            if s <= thr:
                small_step += v
            self.size_hist.append(s)
        if len(self.size_hist) > 400:
            self.size_hist = self.size_hist[-400:]

        a = self.a_flow
        self.small_flow += a * (small_step - self.small_flow)
        self.total_flow += a * (total_step - self.total_flow)
        self.small_scale += 0.01 * (abs(self.small_flow) - self.small_scale)
        self.total_scale += 0.01 * (abs(self.total_flow) - self.total_scale)
        self.small_scale = max(self.small_scale, 1e-6)
        self.total_scale = max(self.total_scale, 1e-6)

        # --- price state ---
        if self.mids:
            d = abs(mid - self.mids[-1])
            self.vol = d if self.vol is None else self.vol + 0.03 * (d - self.vol)
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]
        vol = max(self.vol if self.vol is not None else tick, tick * 0.5)

        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        self.ema_f += 0.1 * (mid - self.ema_f)
        self.ema_s += 0.02 * (mid - self.ema_s)

        m = self.mids
        r8 = (mid - m[-9]) / (vol * math.sqrt(8)) if len(m) > 8 else 0.0
        r30 = (mid - m[-31]) / (vol * math.sqrt(30)) if len(m) > 30 else 0.0
        trend = (self.ema_f - self.ema_s) / (vol * 5.0)
        r8 = max(-5.0, min(5.0, r8))
        r30 = max(-5.0, min(5.0, r30))
        trend = max(-5.0, min(5.0, trend))

        xs = self.small_flow / self.small_scale
        xt = self.total_flow / self.total_scale
        xs = max(-6.0, min(6.0, xs))
        xt = max(-6.0, min(6.0, xt))

        # --- residualise small flow ---
        z = np.array([1.0, xt, r8, r30, trend])
        e = xs - self.resid_rls.predict(z)
        self.resid_rls.update(z, xs)
        self.e_var += 0.02 * (e * e - self.e_var)
        en = e / math.sqrt(max(self.e_var, 1e-6))
        en = max(-4.0, min(4.0, en))

        # --- learn forecast of future return from residual ---
        self.e_hist.append(en)
        if len(self.e_hist) > self.H + 5:
            self.e_hist = self.e_hist[-(self.H + 5):]
        if len(m) > self.H and len(self.e_hist) > self.H:
            y = (mid - m[-1 - self.H]) / (vol * math.sqrt(self.H))
            y = max(-5.0, min(5.0, y))
            self.fc_rls.update(np.array([self.e_hist[-1 - self.H]]), y)

        pred = self.fc_rls.predict(np.array([en]))
        if not np.isfinite(pred):
            pred = 0.0
        self.pred_var += 0.02 * (pred * pred - self.pred_var)
        ps = math.sqrt(max(self.pred_var, 1e-8))

        warm = min(1.0, len(m) / 40.0)
        target = int(round(self.max_pos * warm * math.tanh(pred / (1.2 * ps))))
        target = max(-self.max_pos, min(self.max_pos, target))

        # --- orders ---
        orders = []
        delta = target - pos

        if abs(delta) >= 4:
            q = min(abs(delta), 2 * self.max_qty)
            if delta > 0:
                px = ba + 2 * tick
                while q > 0:
                    self._add(orders, "buy", px, min(q, self.max_qty))
                    q -= self.max_qty
            else:
                px = bb - 2 * tick
                while q > 0:
                    self._add(orders, "sell", px, min(q, self.max_qty))
                    q -= self.max_qty
        elif delta != 0:
            if self.idle >= 2:
                if delta > 0:
                    self._add(orders, "buy", ba, abs(delta))
                else:
                    self._add(orders, "sell", bb, abs(delta))
            else:
                if delta > 0:
                    self._add(orders, "buy", bb, abs(delta))
                else:
                    self._add(orders, "sell", ba, abs(delta))
        else:
            if self.idle >= 2:
                # nudge to stay active: lean in forecast direction, or toward flat at limits
                if pred >= 0 and pos < self.max_pos:
                    self._add(orders, "buy", ba, 1)
                elif pred < 0 and pos > -self.max_pos:
                    self._add(orders, "sell", bb, 1)
                elif pos > 0:
                    self._add(orders, "sell", bb, 1)
                else:
                    self._add(orders, "buy", ba, 1)
            else:
                # light passive two-sided quoting
                if pos < self.max_pos:
                    self._add(orders, "buy", bb, 1)
                if pos > -self.max_pos:
                    self._add(orders, "sell", ba, 1)

        return orders
