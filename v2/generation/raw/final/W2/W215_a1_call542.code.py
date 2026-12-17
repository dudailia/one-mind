# Strategy: Propagator-model transient-impact trader that tracks every new print with a power-law decaying impact kernel, forecasts how much of the trade-driven price impact will relax over the next ~10 steps, removes the part linearly explained by recent 8/30-step returns via online RLS, and holds a contrarian inventory against the expected impact decay.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # trade memory
        self.prev_tape = []
        self.t_steps = []
        self.t_eps = []
        self.avg_abs_v = None
        self.max_age = 300
        self.max_trades = 500

        # propagator kernel G(l) = (1 + l/l0)^(-beta)
        self.l0 = 2.0
        self.beta = 0.6
        self.h = 10.0

        # mid history / volatility
        self.mids = []
        self.var_dm = None

        # z-scoring of raw forecast
        self.r_mean = 0.0
        self.r_var = None
        self.z_alpha = 0.02

        # RLS residualisation vs returns
        self.nf = 3
        self.w = np.zeros(self.nf)
        self.P = np.eye(self.nf) * 10.0
        self.lam = 0.995

        # residual scale
        self.e_var = None

        self.target_f = 0.0

    # ---------- helpers ----------
    def _new_trades(self, tape):
        prev = self.prev_tape
        n_prev = len(prev)
        n_cur = len(tape)
        if n_prev == 0:
            return list(tape)
        # find smallest shift s such that tape[:n_prev-s] == prev[s:]
        for s in range(n_prev + 1):
            m = n_prev - s
            if m > n_cur:
                continue
            if m == 0:
                return list(tape)
            if tape[:m] == prev[s:]:
                return list(tape[m:])
        return list(tape)

    def _kernel(self, ages):
        return np.power(1.0 + ages / self.l0, -self.beta)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0))
        pos = int(obs.get("position", 0))
        best_bid = float(obs.get("best_bid", mid))
        best_ask = float(obs.get("best_ask", mid))
        if not (mid > 0) or math.isnan(mid):
            return []

        # ---- volatility of mid ----
        if self.mids:
            dm = mid - self.mids[-1]
            if self.var_dm is None:
                self.var_dm = max(dm * dm, self.tick * self.tick)
            else:
                self.var_dm = 0.97 * self.var_dm + 0.03 * dm * dm
        self.mids.append(mid)
        if len(self.mids) > 64:
            self.mids = self.mids[-64:]
        sig = math.sqrt(self.var_dm) if self.var_dm else self.tick
        sig = max(sig, 0.25 * self.tick)

        # ---- ingest new prints ----
        prices = obs.get("trade_prices", []) or []
        vols = obs.get("trade_volumes", []) or []
        n = min(len(prices), len(vols))
        tape = [(round(float(prices[i]), 6), float(vols[i])) for i in range(len(prices) - n, len(prices))] if n > 0 else []
        new = self._new_trades(tape) if step > 0 or self.prev_tape else tape
        self.prev_tape = tape
        for _, v in new:
            av = abs(v)
            if av <= 0:
                continue
            if self.avg_abs_v is None:
                self.avg_abs_v = av
            else:
                self.avg_abs_v = 0.98 * self.avg_abs_v + 0.02 * av
            eps = math.copysign(math.sqrt(av / max(self.avg_abs_v, 1e-9)), v)
            self.t_steps.append(step)
            self.t_eps.append(eps)
        # prune
        if self.t_steps:
            cut = 0
            while cut < len(self.t_steps) and step - self.t_steps[cut] > self.max_age:
                cut += 1
            extra = len(self.t_steps) - cut - self.max_trades
            if extra > 0:
                cut += extra
            if cut > 0:
                self.t_steps = self.t_steps[cut:]
                self.t_eps = self.t_eps[cut:]

        # ---- propagator forecast of impact relaxation ----
        if self.t_steps:
            ages = step - np.asarray(self.t_steps, dtype=float) + 1.0
            eps = np.asarray(self.t_eps, dtype=float)
            R = float(np.sum(eps * (self._kernel(ages) - self._kernel(ages + self.h))))
        else:
            R = 0.0

        # z-score
        if self.r_var is None:
            self.r_mean = R
            self.r_var = max(R * R, 1e-6)
        else:
            d = R - self.r_mean
            self.r_mean += self.z_alpha * d
            self.r_var = (1 - self.z_alpha) * self.r_var + self.z_alpha * d * d
        z = (R - self.r_mean) / math.sqrt(max(self.r_var, 1e-9))
        z = max(-5.0, min(5.0, z))

        # ---- residualise against recent returns ----
        m = self.mids
        r8 = (mid - m[-9]) / (sig * math.sqrt(8.0)) if len(m) > 8 else 0.0
        r30 = (mid - m[-31]) / (sig * math.sqrt(30.0)) if len(m) > 30 else 0.0
        r8 = max(-5.0, min(5.0, r8))
        r30 = max(-5.0, min(5.0, r30))
        x = np.array([1.0, r8, r30])
        e = z - float(self.w @ x)
        Px = self.P @ x
        denom = self.lam + float(x @ Px)
        if denom > 1e-9:
            k = Px / denom
            self.w = self.w + k * e
            self.P = (self.P - np.outer(k, Px)) / self.lam
            tr = float(np.trace(self.P))
            if tr > 1e4 or not np.isfinite(tr):
                self.P = np.eye(self.nf) * 10.0
        self.w = np.clip(self.w, -5.0, 5.0)

        if self.e_var is None:
            self.e_var = max(e * e, 0.25)
        else:
            self.e_var = 0.98 * self.e_var + 0.02 * e * e
        es = e / math.sqrt(max(self.e_var, 1e-6))

        if step < 15:
            return []

        # contrarian against expected impact decay (buys -> impact relaxes down -> short)
        raw_target = -math.tanh(es / 1.2) * 0.9 * self.max_pos
        self.target_f = 0.6 * self.target_f + 0.4 * raw_target
        target = int(round(max(-self.max_pos, min(self.max_pos, self.target_f))))

        orders = []
        diff = target - pos
        if abs(diff) >= 2:
            qty = min(abs(diff), self.max_qty)
            side = "buy" if diff > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": int(qty)})
            rem = abs(diff) - qty
            if rem > 0 and len(orders) < self.max_orders:
                q2 = min(rem, self.max_qty)
                if side == "buy":
                    orders.append({"side": "buy", "type": "limit", "price": round(best_bid, 2), "qty": int(q2)})
                else:
                    orders.append({"side": "sell", "type": "limit", "price": round(best_ask, 2), "qty": int(q2)})
        elif abs(diff) == 1:
            if diff > 0:
                orders.append({"side": "buy", "type": "limit", "price": round(best_bid + (self.tick if best_ask - best_bid > 1.5 * self.tick else 0.0), 2), "qty": 1})
            else:
                orders.append({"side": "sell", "type": "limit", "price": round(best_ask - (self.tick if best_ask - best_bid > 1.5 * self.tick else 0.0), 2), "qty": 1})
        else:
            # small two-sided passive quotes skewed by forecast to keep inventory turning over
            sk = 1 if es > 0 else -1
            bid_p = round(best_bid - (self.tick if sk > 0 else 0.0), 2)
            ask_p = round(best_ask + (self.tick if sk < 0 else 0.0), 2)
            if pos < self.max_pos:
                orders.append({"side": "buy", "type": "limit", "price": bid_p, "qty": 1})
            if pos > -self.max_pos:
                orders.append({"side": "sell", "type": "limit", "price": ask_p, "qty": 1})

        return orders[: self.max_orders]
