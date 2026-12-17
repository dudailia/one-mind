# Strategy: Coarse-grained return-pattern Markov forecaster: it classifies the last three 4-step mid moves (up/flat/down, volatility-thresholded) together with the spread regime into one of 54 discrete states, learns online with decay and shrinkage the average 12-step normalised return that follows each state, strips any linear trend/return exposure from that forecast with online RLS, and trades the residual with passive touch orders plus market orders for large or stale gaps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.stride = 4
        self.horizon = 12
        self.n_states = 54

        self.mids = []
        self.hist_cap = 200
        self.vol = None
        self.spread_ema = None
        self.ema_f = None
        self.ema_s = None

        # per-state decayed statistics
        self.st_n = np.zeros(self.n_states)
        self.st_sum = np.zeros(self.n_states)
        self.decay = 0.995
        self.g_n = 0.0
        self.g_sum = 0.0
        self.prior = 5.0

        # pending observations awaiting realised outcome
        self.pending = []

        # RLS orthogonalisation (forecast ~ trend, r8, r30, const)
        self.k = 4
        self.w = np.zeros(self.k)
        self.P = np.eye(self.k) * 100.0
        self.lam = 0.995

        self.res_scale = 0.05
        self.last_pos = 0
        self.idle = 0
        self.step_count = 0

    # ------------------------------------------------------------------
    def _encode(self, spread):
        m = self.mids
        s = self.stride
        if len(m) < 3 * s + 1:
            return None
        thr = 0.5 * self.vol * math.sqrt(s)
        code = 0
        mult = 1
        for k in range(1, 4):
            a = m[-1 - (k - 1) * s]
            b = m[-1 - k * s]
            d = a - b
            if d > thr:
                q = 2
            elif d < -thr:
                q = 0
            else:
                q = 1
            code += q * mult
            mult *= 3
        if self.spread_ema is not None and spread > self.spread_ema * 1.05:
            code += 27
        return code

    def _features(self):
        m = self.mids
        v = self.vol
        trend = (self.ema_f - self.ema_s) / (v * math.sqrt(20.0))
        r8 = (m[-1] - m[-9]) / (v * math.sqrt(8.0)) if len(m) > 8 else 0.0
        r30 = (m[-1] - m[-31]) / (v * math.sqrt(30.0)) if len(m) > 30 else 0.0
        x = np.array([trend, r8, r30, 1.0])
        x[:3] = np.clip(x[:3], -5.0, 5.0)
        return x

    def _rls_update(self, x, y):
        Px = self.P.dot(x)
        denom = self.lam + float(x.dot(Px))
        if denom <= 1e-12:
            return
        g = Px / denom
        err = y - float(self.w.dot(x))
        self.w = self.w + g * err
        self.P = (self.P - np.outer(g, Px)) / self.lam
        # keep P bounded
        tr = float(np.trace(self.P))
        if tr > 1e5 or not np.isfinite(tr):
            self.P = np.eye(self.k) * 100.0

    # ------------------------------------------------------------------
    def on_tick(self, obs: dict) -> list:
        self.step_count += 1
        mid = float(obs.get("mid", 0.0))
        best_bid = float(obs.get("best_bid", mid))
        best_ask = float(obs.get("best_ask", mid))
        spread = float(obs.get("spread", max(best_ask - best_bid, self.tick)))
        pos = int(obs.get("position", 0))
        step = int(obs.get("step", self.step_count))

        if not np.isfinite(mid) or mid <= 0:
            return []

        # activity bookkeeping
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # state updates
        if self.mids:
            dm = abs(mid - self.mids[-1])
            if self.vol is None:
                self.vol = max(dm, self.tick)
            else:
                self.vol = 0.97 * self.vol + 0.03 * dm
        if self.vol is None:
            self.vol = self.tick
        self.vol = max(self.vol, 0.5 * self.tick)

        self.spread_ema = spread if self.spread_ema is None else 0.98 * self.spread_ema + 0.02 * spread
        self.ema_f = mid if self.ema_f is None else self.ema_f + (2.0 / 11.0) * (mid - self.ema_f)
        self.ema_s = mid if self.ema_s is None else self.ema_s + (2.0 / 41.0) * (mid - self.ema_s)

        self.mids.append(mid)
        if len(self.mids) > self.hist_cap:
            self.mids.pop(0)

        # resolve matured pending observations
        while self.pending and step - self.pending[0][0] >= self.horizon:
            t0, st, m0, v0 = self.pending.pop(0)
            r = (mid - m0) / (v0 * math.sqrt(self.horizon))
            r = max(-6.0, min(6.0, r))
            self.st_n[st] = self.decay * self.st_n[st] + 1.0
            self.st_sum[st] = self.decay * self.st_sum[st] + r
            self.g_n = 0.999 * self.g_n + 1.0
            self.g_sum = 0.999 * self.g_sum + r

        state = self._encode(spread)
        target = 0
        if state is not None:
            self.pending.append((step, state, mid, self.vol))
            if len(self.pending) > 100:
                self.pending.pop(0)

            g_mean = self.g_sum / self.g_n if self.g_n > 0 else 0.0
            f = self.st_sum[state] / (self.st_n[state] + self.prior) - g_mean * (
                self.st_n[state] / (self.st_n[state] + self.prior))

            if len(self.mids) > 40:
                x = self._features()
                res = f - float(self.w.dot(x))
                self._rls_update(x, f)
                self.res_scale = 0.98 * self.res_scale + 0.02 * abs(res)
                sc = max(self.res_scale, 1e-4)
                if self.g_n > 30:
                    target = int(round(self.max_pos * math.tanh(res / (1.5 * sc))))

        target = max(-self.max_pos, min(self.max_pos, target))
        gap = target - pos
        orders = []
        if gap == 0:
            return orders

        side = "buy" if gap > 0 else "sell"
        agap = abs(gap)
        tick = self.tick

        use_market = agap >= 8 or (self.idle >= 3 and agap >= 1)
        if use_market:
            mq = min(agap, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": int(mq)})
            rem = agap - mq
        else:
            rem = agap

        if rem > 0 and len(orders) < self.max_orders:
            lq = min(rem, self.max_qty)
            inside = spread >= 2 * tick - 1e-9
            if side == "buy":
                px = best_bid + tick if inside else best_bid
                px = min(px, best_ask - tick) if inside else px
            else:
                px = best_ask - tick if inside else best_ask
                px = max(px, best_bid + tick) if inside else px
            px = round(round(px / tick) * tick, 2)
            if px > 0:
                orders.append({"side": side, "type": "limit", "price": float(px), "qty": int(lq)})

        return orders
