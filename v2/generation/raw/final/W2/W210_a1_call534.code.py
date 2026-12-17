# Strategy: Builds a decaying volume-at-price profile from newly printed trades, measures where the mid sits relative to the profile's volume-weighted median scaled by its 70% value-area width, removes (via online recursive least squares) the part of that dislocation explained by EMA-crossover trend and 30-step return, and holds a contrarian inventory against the trend-orthogonal residual, tracked every step with small market and touch orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # volume profile (price-in-ticks -> decayed volume), growing-weight trick
        self.profile = {}
        self.decay_lambda = math.log(2.0) / 400.0  # half-life ~400 steps
        self.wscale_step0 = 0

        self.prev_trades = []

        # trend features
        self.ema_fast = None
        self.ema_slow = None
        self.var_ret = 1e-8
        self.mids = []
        self.last_mid = None

        # RLS orthogonalisation: sig ~ theta . [trend, r30n, 1]
        self.theta = np.zeros(3)
        self.P = np.eye(3) * 50.0
        self.rls_lambda = 0.995
        self.resid_var = 1.0

        self.idle = 0
        self.last_pos = 0
        self.last_dir = 1

    # ---------- helpers ----------
    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        new = cur
        if prev:
            n_prev = len(prev)
            found = False
            for s in range(0, n_prev + 1):
                overlap = prev[s:]
                k = len(overlap)
                if k <= len(cur) and cur[:k] == overlap:
                    new = cur[k:]
                    found = True
                    break
            if not found:
                new = cur
        self.prev_trades = cur
        return new

    def _add_to_profile(self, trades, step):
        if not trades:
            return
        w = math.exp(self.decay_lambda * (step - self.wscale_step0))
        for p, v in trades:
            try:
                key = int(round(float(p) / self.tick))
            except Exception:
                continue
            amt = abs(float(v)) * w
            if amt <= 0 or not math.isfinite(amt):
                continue
            self.profile[key] = self.profile.get(key, 0.0) + amt

    def _rescale_profile(self, step):
        # renormalise weights periodically to avoid overflow and prune tiny bins
        shift = step - self.wscale_step0
        if shift < 200:
            return
        f = math.exp(-self.decay_lambda * shift)
        newp = {}
        tot = 0.0
        for k, v in self.profile.items():
            nv = v * f
            newp[k] = nv
            tot += nv
        thr = tot * 1e-5
        self.profile = {k: v for k, v in newp.items() if v > thr}
        self.wscale_step0 = step

    def _profile_stats(self):
        if len(self.profile) < 3:
            return None
        keys = sorted(self.profile.keys())
        ws = np.array([self.profile[k] for k in keys], dtype=float)
        tot = ws.sum()
        if tot <= 0 or not math.isfinite(tot):
            return None
        cum = np.cumsum(ws) / tot
        karr = np.array(keys, dtype=float)
        lo = karr[min(int(np.searchsorted(cum, 0.15)), len(karr) - 1)]
        med = karr[min(int(np.searchsorted(cum, 0.50)), len(karr) - 1)]
        hi = karr[min(int(np.searchsorted(cum, 0.85)), len(karr) - 1)]
        return lo, med, hi

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0))
        best_bid = float(obs.get("best_bid", mid))
        best_ask = float(obs.get("best_ask", mid))
        pos = int(obs.get("position", 0))
        if not math.isfinite(mid) or mid <= 0:
            return []

        # track activity
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # --- profile update ---
        prices = obs.get("trade_prices", []) or []
        vols = obs.get("trade_volumes", []) or []
        n = min(len(prices), len(vols))
        new = self._new_trades(list(prices[-n:]) if n else [], list(vols[-n:]) if n else [])
        self._add_to_profile(new, step)
        if step % 50 == 0:
            self._rescale_profile(step)

        # --- trend features ---
        if self.last_mid is not None and self.last_mid > 0:
            r = math.log(mid / self.last_mid)
            if math.isfinite(r):
                self.var_ret = 0.97 * self.var_ret + 0.03 * r * r
        self.last_mid = mid
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
        else:
            self.ema_fast += (2.0 / 21.0) * (mid - self.ema_fast)
            self.ema_slow += (2.0 / 81.0) * (mid - self.ema_slow)
        self.mids.append(mid)
        if len(self.mids) > 31:
            self.mids.pop(0)
        sd = math.sqrt(max(self.var_ret, 1e-12))
        trend = (math.log(self.ema_fast / self.ema_slow)) / (sd * math.sqrt(30.0))
        r30 = math.log(mid / self.mids[0]) / (sd * math.sqrt(max(len(self.mids) - 1, 1)))
        trend = max(-5.0, min(5.0, trend))
        r30 = max(-5.0, min(5.0, r30))

        # --- profile dislocation signal ---
        stats = self._profile_stats()
        target = 0
        if stats is not None:
            lo, med, hi = stats
            width = max((hi - lo) / 2.0, 2.0)
            sig = (mid / self.tick - med) / width
            sig = max(-4.0, min(4.0, sig))

            x = np.array([trend, r30, 1.0])
            pred = float(x @ self.theta)
            err = sig - pred
            Px = self.P @ x
            denom = self.rls_lambda + float(x @ Px)
            if denom > 1e-9:
                k = Px / denom
                self.theta = self.theta + k * err
                self.P = (self.P - np.outer(k, Px)) / self.rls_lambda
                if not np.all(np.isfinite(self.P)) or np.trace(self.P) > 1e6:
                    self.P = np.eye(3) * 50.0
                if not np.all(np.isfinite(self.theta)):
                    self.theta = np.zeros(3)
            self.resid_var = 0.98 * self.resid_var + 0.02 * err * err
            z = err / math.sqrt(max(self.resid_var, 1e-6))
            warm = min(1.0, step / 60.0)
            target = int(round(-0.9 * self.max_pos * math.tanh(0.8 * z) * warm))
        target = max(-self.max_pos, min(self.max_pos, target))

        # --- execution ---
        orders = []
        gap = target - pos
        if abs(gap) >= 2:
            qty = min(self.max_qty, abs(gap))
            side = "buy" if gap > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": int(qty)})
            self.last_dir = 1 if gap > 0 else -1
        elif abs(gap) == 1:
            if gap > 0:
                orders.append({"side": "buy", "type": "limit", "price": round(best_bid, 2), "qty": 1})
            else:
                orders.append({"side": "sell", "type": "limit", "price": round(best_ask, 2), "qty": 1})
            if self.idle >= 2:
                orders = [{"side": "buy" if gap > 0 else "sell", "type": "market", "qty": 1}]
            self.last_dir = 1 if gap > 0 else -1
        else:
            if self.idle >= 2:
                # keep inventory live: nudge one lot, alternating, around the target
                d = -self.last_dir
                if pos >= self.max_pos:
                    d = -1
                elif pos <= -self.max_pos:
                    d = 1
                orders.append({"side": "buy" if d > 0 else "sell", "type": "market", "qty": 1})
                self.last_dir = d

        return orders[: self.max_orders]
