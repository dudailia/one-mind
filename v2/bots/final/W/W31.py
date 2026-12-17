# Strategy: Learns a Bouchaud-style impact kernel online by recursive least squares, mapping current and lagged per-step reconstructed signed trade flow onto each step's mid change, then sums the kernel-implied impact over the last 10 steps and compares it with the realized 10-step move, strips out everything explained by the mid's own 1/3/10-step returns via exponentially weighted regression, and trades the remaining flow-implied-but-unrealized impact gap toward a tanh-scaled target.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        # impact kernel RLS: lags 0..4, avg lags 5..9, intercept
        self.kdim = 7
        self.lam = 0.998
        self.theta = np.array([0.25, 0.08, 0.04, 0.02, 0.01, 0.01, 0.0])
        self.P = np.eye(self.kdim) * 0.5
        self.prev_trades = []
        self.mids = []
        self.flows = []
        self.impacts = []
        self.flow_var = 1.0
        self.vol = None
        self.W = 10
        # residualization regression on [r10, r3, r1, 1]
        self.zdim = 4
        self.rdecay = 0.99
        self.Szz = np.eye(self.zdim) * 1.0
        self.Szs = np.zeros(self.zdim)
        self.res_var = 1.0
        self.last_pos = 0
        self.idle = 0

    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        self.prev_trades = cur
        if not prev:
            return []
        m = min(len(prev), len(cur))
        for n in range(m, 0, -1):
            if prev[-n:] == cur[:n]:
                return cur[n:]
        return cur

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        mid = float(obs["mid"])
        pos = int(obs.get("position", 0))
        best_bid = float(obs.get("best_bid", mid - self.tick / 2))
        best_ask = float(obs.get("best_ask", mid + self.tick / 2))
        spread = float(obs.get("spread", best_ask - best_bid))

        tp = list(obs.get("trade_prices", []) or [])
        tv = list(obs.get("trade_volumes", []) or [])
        new = self._new_trades(tp, tv)

        raw_flow = float(sum(v for _, v in new))
        self.flow_var = 0.98 * self.flow_var + 0.02 * raw_flow * raw_flow
        fsd = math.sqrt(max(self.flow_var, 1e-9))
        nf = max(-4.0, min(4.0, raw_flow / fsd))
        self.flows.append(nf)
        if len(self.flows) > 12:
            self.flows.pop(0)

        prev_mid = self.mids[-1] if self.mids else mid
        dm = mid - prev_mid
        if self.mids:
            if self.vol is None:
                self.vol = max(abs(dm), self.tick)
            else:
                self.vol = 0.97 * self.vol + 0.03 * abs(dm)
        vol = max(self.vol if self.vol is not None else self.tick, self.tick * 0.5)
        self.mids.append(mid)
        if len(self.mids) > 15:
            self.mids.pop(0)

        fl = self.flows

        def lag(k):
            return fl[-1 - k] if len(fl) > k else 0.0

        x = np.array([lag(0), lag(1), lag(2), lag(3), lag(4),
                      sum(lag(k) for k in range(5, 10)) / 5.0, 1.0])

        # contemporaneous impact kernel update: 1-step mid change on flow lags
        if len(self.mids) >= 2:
            y = max(-5.0, min(5.0, dm / vol))
            Px = self.P @ x
            denom = self.lam + float(x @ Px)
            if denom > 1e-9:
                k = Px / denom
                err = y - float(x @ self.theta)
                self.theta = np.clip(self.theta + k * err, -3.0, 3.0)
                self.P = (self.P - np.outer(k, Px)) / self.lam
                tr = float(np.trace(self.P))
                if not np.isfinite(tr) or tr > 1e4:
                    self.P = np.eye(self.kdim) * 0.5

        fitted = float(self.theta[:-1] @ x[:-1])
        self.impacts.append(fitted)
        if len(self.impacts) > self.W:
            self.impacts.pop(0)

        def ret(n):
            if len(self.mids) > n:
                r = (self.mids[-1] - self.mids[-1 - n]) / (vol * math.sqrt(n))
                return max(-4.0, min(4.0, r))
            return 0.0

        n_w = min(self.W, len(self.mids) - 1)
        if n_w >= 1:
            act = (self.mids[-1] - self.mids[-1 - n_w]) / vol
            impl = sum(self.impacts[-n_w:])
            gap = (impl - act) / math.sqrt(n_w)
        else:
            gap = 0.0
        gap = max(-5.0, min(5.0, gap))

        # strip out the part explained by the mid's own recent moves
        z = np.array([ret(10), ret(3), ret(1), 1.0])
        d = self.rdecay
        self.Szz = d * self.Szz + np.outer(z, z)
        self.Szs = d * self.Szs + z * gap
        try:
            beta = np.linalg.solve(self.Szz + 0.5 * np.eye(self.zdim), self.Szs)
        except Exception:
            beta = np.zeros(self.zdim)
        resid = gap - float(beta @ z)
        self.res_var = 0.98 * self.res_var + 0.02 * resid * resid
        rs = math.sqrt(max(self.res_var, 1e-6))
        sig = resid / (1.2 * rs)

        target = int(round(self.max_pos * math.tanh(sig)))
        target = max(-self.max_pos, min(self.max_pos, target))

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        diff = target - pos
        if diff == 0 and self.idle >= 3:
            diff = 2 if target > 0 or (target == 0 and pos < 0) else -2
        orders = []
        if diff == 0:
            return orders
        side = "buy" if diff > 0 else "sell"
        room = (self.max_pos - pos) if diff > 0 else (self.max_pos + pos)
        qty = min(abs(diff), self.max_qty, room)
        if qty <= 0:
            return orders

        aggressive = abs(diff) >= 6 or (abs(diff) >= 2 and self.idle >= 2)
        if aggressive:
            orders.append({"side": side, "type": "market", "qty": int(qty)})
        else:
            if spread > 1.5 * self.tick:
                px = best_bid + self.tick if side == "buy" else best_ask - self.tick
            else:
                px = best_bid if side == "buy" else best_ask
            px = round(round(px / self.tick) * self.tick, 2)
            orders.append({"side": side, "type": "limit", "price": px, "qty": int(qty)})
        return orders[: self.max_orders]
