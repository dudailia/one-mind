# Strategy: Learns a Bouchaud-style propagator by online recursive least squares, mapping lagged per-step reconstructed signed trade flow onto the next 3-step mid return while controlling for recent mid momentum, then trades only the flow-driven part of the forecast as delayed impact not yet priced in, stepping toward a tanh-scaled target with passive and aggressive orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.H = 3
        self.dim = 9
        self.lam = 0.995
        self.theta = np.array([0.30, 0.15, 0.08, 0.03, -0.02, 0.10, 0.0, 0.0, 0.0])
        self.P = np.eye(self.dim) * 1.0
        self.prev_trades = []
        self.mids = []
        self.flows = []
        self.feat_hist = []
        self.flow_var = 1.0
        self.vol = None
        self.pred_var = 0.01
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
        step = obs.get("step", 0)
        mid = float(obs["mid"])
        pos = int(obs.get("position", 0))
        best_bid = float(obs.get("best_bid", mid - self.tick / 2))
        best_ask = float(obs.get("best_ask", mid + self.tick / 2))
        spread = float(obs.get("spread", best_ask - best_bid))

        tp = list(obs.get("trade_prices", []) or [])
        tv = list(obs.get("trade_volumes", []) or [])
        first = not self.prev_trades and step == 0
        new = self._new_trades(tp, tv)
        if first:
            new = []

        raw_flow = float(sum(v for _, v in new))
        nb = sum(1 for _, v in new if v > 0)
        ns = sum(1 for _, v in new if v < 0)
        cnt_imb = (nb - ns) / (nb + ns + 1.0)

        self.flow_var = 0.98 * self.flow_var + 0.02 * raw_flow * raw_flow
        fsd = math.sqrt(max(self.flow_var, 1e-9))
        nf = max(-4.0, min(4.0, raw_flow / fsd)) if fsd > 1e-9 else 0.0
        self.flows.append(nf)
        if len(self.flows) > 20:
            self.flows.pop(0)

        # volatility
        if self.mids:
            dm = abs(mid - self.mids[-1])
            if self.vol is None:
                self.vol = max(dm, self.tick)
            else:
                self.vol = 0.97 * self.vol + 0.03 * dm
        vol = max(self.vol if self.vol is not None else self.tick, self.tick * 0.5)
        self.mids.append(mid)
        if len(self.mids) > 20:
            self.mids.pop(0)

        fl = self.flows
        def lag(k):
            return fl[-1 - k] if len(fl) > k else 0.0
        def avg(a, b):
            vals = [lag(k) for k in range(a, b + 1)]
            return sum(vals) / len(vals)

        r1 = (self.mids[-1] - self.mids[-2]) / vol if len(self.mids) >= 2 else 0.0
        r5 = (self.mids[-1] - self.mids[-6]) / (vol * math.sqrt(5)) if len(self.mids) >= 6 else 0.0
        r1 = max(-4.0, min(4.0, r1))
        r5 = max(-4.0, min(4.0, r5))
        x = np.array([lag(0), lag(1), lag(2), avg(3, 5), avg(6, 11),
                      cnt_imb, r1, r5, 1.0])

        # RLS update with features from H steps ago
        self.feat_hist.append(x)
        if len(self.feat_hist) > self.H + 1:
            self.feat_hist.pop(0)
        if len(self.feat_hist) == self.H + 1 and len(self.mids) > self.H:
            xo = self.feat_hist[0]
            y = (mid - self.mids[-1 - self.H]) / (vol * math.sqrt(self.H))
            y = max(-4.0, min(4.0, y))
            Px = self.P @ xo
            denom = self.lam + float(xo @ Px)
            if denom > 1e-9:
                k = Px / denom
                err = y - float(xo @ self.theta)
                self.theta = self.theta + k * err
                self.P = (self.P - np.outer(k, Px)) / self.lam
                tr = float(np.trace(self.P))
                if not np.isfinite(tr) or tr > 1e4:
                    self.P = np.eye(self.dim)
                self.theta = np.clip(self.theta, -3.0, 3.0)

        # flow-only (propagator) part of the forecast, orthogonal to momentum terms
        pred = float(self.theta[:6] @ x[:6])
        self.pred_var = 0.98 * self.pred_var + 0.02 * pred * pred
        scale = 1.5 * math.sqrt(max(self.pred_var, 1e-6))
        target = int(round(self.max_pos * math.tanh(pred / scale)))
        target = max(-self.max_pos, min(self.max_pos, target))

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        diff = target - pos
        orders = []
        if diff == 0:
            return orders
        side = "buy" if diff > 0 else "sell"
        room = (self.max_pos - pos) if diff > 0 else (self.max_pos + pos)
        qty = min(abs(diff), self.max_qty, room)
        if qty <= 0:
            return orders

        aggressive = abs(diff) >= 8 or (abs(diff) >= 3 and self.idle >= 2)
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
