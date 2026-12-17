# Strategy: Slow "flow-adjusted price residual" strategy that estimates price impact per unit of signed trade flow online, accumulates the price drift that trade flow does not explain (latent passive demand or supply), combines it with a slowly smoothed full-depth (5-level) book imbalance, and holds a position for roughly 300-1500 steps that it sizes by conviction and adjusts one or two shares at a time as the slow signal evolves.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # EMA coefficients
        self.a_lam = 2.0 / (2000 + 1)   # impact coefficient estimation
        self.a_res = 2.0 / (500 + 1)    # residual drift accumulation
        self.a_dep = 2.0 / (400 + 1)    # slow depth imbalance
        self.a_norm = 2.0 / (3000 + 1)  # normalisation of slow signals
        self.a_sig = 2.0 / (100 + 1)    # final signal smoothing
        self.a_fast = 2.0 / (20 + 1)    # reference for signal slope
        self.a_vol = 2.0 / (500 + 1)    # per-step volatility

        self.prev_trades = None
        self.prev_mid = None

        # impact regression moments
        self.cov_mf = 0.0
        self.var_f = 1e-9
        self.lam = 0.0

        self.res = 0.0
        self.res_var = 1e-12
        self.dep = 0.0
        self.dep_var = 1e-12
        self.S = 0.0
        self.S_fast = 0.0
        self.slope_var = 1e-6
        self.vol = 0.0

        self.n = 0
        self.warmup = 250

        # position state machine
        self.side = 0           # +1 long, -1 short, 0 flat
        self.entry_price = 0.0
        self.hold = 0
        self.cooldown = False
        self.enter_th = 0.8
        self.exit_th = 0.1
        self.max_hold = 1500
        self.min_hold = 300

    # ---------- helpers ----------
    def _new_signed_volume(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        self.prev_trades = cur
        if prev is None:
            return 0.0
        L = len(prev)
        new = cur
        for m in range(0, L + 1):
            k = L - m
            if k <= len(cur) and cur[:k] == prev[m:]:
                new = cur[k:]
                break
        s = 0.0
        for _, v in new:
            s += float(v)
        return s

    def _depth_imbalance(self, bids, asks):
        bq = 0.0
        aq = 0.0
        for i, lvl in enumerate(bids[:5]):
            bq += float(lvl[1]) / (1.0 + 0.3 * i)
        for i, lvl in enumerate(asks[:5]):
            aq += float(lvl[1]) / (1.0 + 0.3 * i)
        tot = bq + aq
        if tot <= 0:
            return 0.0
        return (bq - aq) / tot

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []
        if mid <= 0:
            return []

        fv = self._new_signed_volume(obs.get("trade_prices", []) or [],
                                     obs.get("trade_volumes", []) or [])
        dm = 0.0 if self.prev_mid is None else mid - self.prev_mid
        self.prev_mid = mid
        self.n += 1

        # volatility per step
        self.vol = (1 - self.a_vol) * self.vol + self.a_vol * abs(dm) if self.n > 1 else abs(dm)

        # online impact coefficient: dm ~ lam * fv
        self.cov_mf = (1 - self.a_lam) * self.cov_mf + self.a_lam * dm * fv
        self.var_f = (1 - self.a_lam) * self.var_f + self.a_lam * fv * fv
        if self.var_f > 1e-9:
            self.lam = self.cov_mf / self.var_f

        # unexplained drift
        e = dm - self.lam * fv
        self.res = (1 - self.a_res) * self.res + self.a_res * e
        self.res_var = (1 - self.a_norm) * self.res_var + self.a_norm * self.res * self.res
        res_n = self.res / math.sqrt(self.res_var + 1e-14)

        # slow full-depth imbalance
        d = self._depth_imbalance(bids, asks)
        self.dep = (1 - self.a_dep) * self.dep + self.a_dep * d
        self.dep_var = (1 - self.a_norm) * self.dep_var + self.a_norm * self.dep * self.dep
        dep_n = self.dep / math.sqrt(self.dep_var + 1e-14)

        raw = 0.6 * max(-4.0, min(4.0, res_n)) + 0.4 * max(-4.0, min(4.0, dep_n))
        self.S = (1 - self.a_sig) * self.S + self.a_sig * raw
        self.S_fast = (1 - self.a_fast) * self.S_fast + self.a_fast * self.S
        slope = self.S - self.S_fast
        self.slope_var = (1 - self.a_vol) * self.slope_var + self.a_vol * slope * slope
        slope_n = slope / math.sqrt(self.slope_var + 1e-12)

        if self.n < self.warmup:
            return []

        S = self.S

        # ----- position state machine (slow timescale) -----
        if self.side != 0:
            self.hold += 1
            adverse = (self.entry_price - mid) * self.side
            stop_dist = 4.0 * max(self.vol, self.tick) * math.sqrt(500.0)
            exit_now = False
            if self.hold >= self.min_hold and S * self.side < self.exit_th:
                exit_now = True
            if S * self.side < -self.enter_th:      # strong reversal overrides min hold
                exit_now = True
            if adverse > stop_dist:
                exit_now = True
            if self.hold >= self.max_hold:
                exit_now = True
                self.cooldown = True
            if exit_now:
                self.side = 0
                self.hold = 0
        else:
            if self.cooldown and abs(S) < 0.3:
                self.cooldown = False
            if not self.cooldown:
                if S > self.enter_th:
                    self.side = 1
                    self.entry_price = mid
                    self.hold = 0
                elif S < -self.enter_th:
                    self.side = -1
                    self.entry_price = mid
                    self.hold = 0

        # ----- target position -----
        if self.side != 0:
            strength = min(1.0, max(0.25, abs(S) / 2.0))
            core = self.side * 0.9 * self.max_pos * strength
        else:
            core = 0.0
        fine = 5.0 * math.tanh(slope_n)   # follow the evolution of the slow signal
        target = int(round(core + fine))
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        if diff == 0:
            return []

        step_q = 1 if abs(diff) <= 6 else 2
        qty = min(abs(diff), step_q, self.max_qty)

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        if diff > 0:
            px = float(best_ask) if best_ask and best_ask > 0 else mid + self.tick
            return [{"side": "buy", "type": "limit", "price": round(px, 2), "qty": int(qty)}]
        else:
            px = float(best_bid) if best_bid and best_bid > 0 else mid - self.tick
            return [{"side": "sell", "type": "limit", "price": round(px, 2), "qty": int(qty)}]
