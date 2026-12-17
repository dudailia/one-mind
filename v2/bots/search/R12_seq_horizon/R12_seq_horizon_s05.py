# Strategy: Long-horizon flow-adjusted residual reversion that estimates the market's price impact per unit of signed trade flow, measures how far the ~800-step price move has drifted beyond what cumulative order flow justifies, and leans against that unexplained drift with a position that is built and unwound in 1-3 share steps over hundreds of steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = params.get("tick_size", 0.01)
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.cap = int(self.max_pos * 0.85)

        self.W = 800                 # residual lookback window (steps)
        self.min_hist = 120
        self.hist_len = 4000

        self.mids = []
        self.cumflow = []
        self.F = 0.0

        self.prev_tp = []
        self.prev_tv = []

        self.prev_mid = None
        self.e_fd = 0.0              # EMA of flow * dmid
        self.e_ff = 1e-9             # EMA of flow^2
        self.e_dd = 1e-8             # EMA of dmid^2
        self.a_lam = 1.0 / 600.0

        self.z_s = 0.0
        self.a_z = 1.0 / 180.0

        self.idle = 0
        self.dither_period = 41.0
        self.dither_amp = 4.0

    def _new_flow(self, tp, tv):
        prev_tp, prev_tv = self.prev_tp, self.prev_tv
        n_prev, n_cur = len(prev_tp), len(tp)
        new_start = 0
        if n_prev > 0 and n_cur > 0:
            found = False
            for s in range(n_prev):
                m = n_prev - s
                if m > n_cur:
                    continue
                ok = True
                for i in range(m):
                    if prev_tp[s + i] != tp[i] or prev_tv[s + i] != tv[i]:
                        ok = False
                        break
                if ok:
                    new_start = m
                    found = True
                    break
            if not found:
                new_start = 0
        flow = 0.0
        for i in range(new_start, n_cur):
            flow += float(tv[i])
        self.prev_tp = list(tp)
        self.prev_tv = list(tv)
        return flow

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0))
        pos = int(obs.get("position", 0))
        tp = list(obs.get("trade_prices", []) or [])
        tv = list(obs.get("trade_volumes", []) or [])

        if not (mid > 0) or math.isnan(mid):
            return []

        flow = self._new_flow(tp, tv)

        # online impact (lambda) and volatility estimates
        if self.prev_mid is not None:
            dm = mid - self.prev_mid
            a = self.a_lam
            self.e_fd = (1 - a) * self.e_fd + a * flow * dm
            self.e_ff = (1 - a) * self.e_ff + a * flow * flow
            self.e_dd = (1 - a) * self.e_dd + a * dm * dm
        self.prev_mid = mid

        self.F += flow
        self.mids.append(mid)
        self.cumflow.append(self.F)
        if len(self.mids) > self.hist_len:
            self.mids = self.mids[-self.W - 10:]
            self.cumflow = self.cumflow[-self.W - 10:]

        n = len(self.mids)
        core = 0.0
        if n > self.min_hist:
            L = min(self.W, n - 1)
            dP = mid - self.mids[-1 - L]
            dF = self.F - self.cumflow[-1 - L]
            lam = self.e_fd / self.e_ff if self.e_ff > 1e-9 else 0.0
            lam = max(0.0, lam)
            resid = dP - lam * dF
            sig = math.sqrt(max(self.e_dd, 1e-10)) * math.sqrt(L)
            sig = max(sig, 2 * self.tick)
            z = resid / sig
            if math.isnan(z) or math.isinf(z):
                z = 0.0
            z = max(-4.0, min(4.0, z))
            self.z_s = (1 - self.a_z) * self.z_s + self.a_z * z
            # fade the part of the move that flow does not explain
            core = -self.cap * math.tanh(self.z_s / 0.9)
            ramp = min(1.0, (n - self.min_hist) / 300.0)
            core *= ramp

        # small breathing component keeps adjustments flowing around the slow core
        dither = self.dither_amp * math.sin(2.0 * math.pi * step / self.dither_period)
        target = core + dither
        target = max(-self.cap, min(self.cap, target))
        tgt = int(round(target))

        diff = tgt - pos
        qty = 0
        side = None
        if abs(diff) >= 1:
            qty = min(3, abs(diff), self.max_qty)
            if abs(diff) >= 8:
                qty = min(3, self.max_qty)
            elif abs(diff) >= 3:
                qty = 2
            else:
                qty = 1
            side = "buy" if diff > 0 else "sell"
        elif self.idle >= 2:
            # nudge one share toward the slow core (or away if sitting on it)
            c = int(round(core))
            if c > pos:
                side = "buy"
            elif c < pos:
                side = "sell"
            else:
                side = "buy" if (step // 7) % 2 == 0 else "sell"
            qty = 1

        orders = []
        if side is not None and qty > 0:
            if side == "buy" and pos + qty > self.max_pos:
                qty = self.max_pos - pos
            if side == "sell" and pos - qty < -self.max_pos:
                qty = pos + self.max_pos
            if qty > 0:
                orders.append({"side": side, "type": "market", "qty": int(qty)})

        if orders:
            self.idle = 0
        else:
            self.idle += 1
        return orders
