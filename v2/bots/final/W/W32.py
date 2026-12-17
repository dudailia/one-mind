# Strategy: Slow parabolic-curvature trader that fits a rolling quadratic to the last 60 mid prices, z-scores the fitted acceleration, strips out everything explained by short-horizon reversal cues (3-step return, trade-VWAP stretch), the 10-step return and the fitted slope via exponentially weighted regression, then learns online the sign and strength with which the smoothed residual curvature predicts the next 10-step move and trades toward that forecast with market orders for large gaps plus passive touch quotes.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.N = 60
        tau = (np.arange(self.N) - (self.N - 1)) / float(self.N)
        X = np.column_stack([np.ones(self.N), tau, tau * tau])
        self.P = np.linalg.pinv(X)
        self.mids = []
        self.vol = None
        self.raw_var = None
        self.nf = 4
        self.A = np.eye(self.nf) * 1.0
        self.b = np.zeros(self.nf)
        self.decay = 0.995
        self.sig = 0.0
        self.sig_hist = []
        self.H = 10
        self.Sxx = 0.0
        self.Sxy = 0.0
        self.fdecay = 0.997
        self.prior_g = 0.1
        self.prior_lam = 20.0
        self.pred_var = None

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    @staticmethod
    def _clip(x, lo=-5.0, hi=5.0):
        if x != x:
            return 0.0
        return max(lo, min(hi, x))

    def _logic(self, obs):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if bb is None or not (bb > 0):
            bb = bids[0][0] if bids else None
        if ba is None or not (ba > 0):
            ba = asks[0][0] if asks else None
        if mid is None or not (mid > 0) or (isinstance(mid, float) and math.isnan(mid)):
            if bb is not None and ba is not None:
                mid = 0.5 * (bb + ba)
            elif self.mids:
                mid = self.mids[-1]
            else:
                return []
        if bb is None:
            bb = mid - self.tick
        if ba is None:
            ba = mid + self.tick

        pos = int(obs.get("position", 0))
        if self.mids:
            a = abs(mid - self.mids[-1])
            if self.vol is None:
                self.vol = max(a, self.tick)
            else:
                self.vol = 0.98 * self.vol + 0.02 * a
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]
        vol = max(self.vol if self.vol is not None else self.tick, 0.25 * self.tick)

        # trade VWAP stretch (a cue to be orthogonalized away)
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        stretch = 0.0
        n = min(len(tp), len(tv))
        if n > 0:
            p = np.asarray(tp[-n:], dtype=float)
            w = np.abs(np.asarray(tv[-n:], dtype=float))
            sw = float(w.sum())
            if sw > 0:
                vwap = float((p * w).sum() / sw)
                stretch = (mid - vwap) / (vol * math.sqrt(10.0))

        target = 0
        if len(self.mids) >= self.N:
            y = np.asarray(self.mids[-self.N:], dtype=float)
            c = self.P @ y
            slope = c[1] / self.N
            curv = c[2] / (self.N * self.N)
            raw = curv * 100.0 / vol
            if self.raw_var is None:
                self.raw_var = raw * raw + 1e-6
            else:
                self.raw_var = 0.995 * self.raw_var + 0.005 * raw * raw
            z = self._clip(raw / math.sqrt(self.raw_var + 1e-12), -4.0, 4.0)

            m = self.mids
            ret3 = (m[-1] - m[-4]) / (vol * math.sqrt(3.0)) if len(m) >= 4 else 0.0
            ret10 = (m[-1] - m[-11]) / (vol * math.sqrt(10.0)) if len(m) >= 11 else 0.0
            f = np.array([
                self._clip(ret3),
                self._clip(stretch),
                self._clip(ret10),
                self._clip(slope * 10.0 / vol),
            ])
            self.A = self.decay * self.A + np.outer(f, f)
            self.b = self.decay * self.b + f * z
            beta = np.linalg.solve(self.A + 1.0 * np.eye(self.nf), self.b)
            resid = z - float(beta @ f)

            self.sig = 0.88 * self.sig + 0.12 * resid
            self.sig_hist.append(self.sig)
            if len(self.sig_hist) > self.H + 5:
                self.sig_hist = self.sig_hist[-(self.H + 5):]

            # learn how past residual curvature predicts the subsequent 10-step move
            if len(self.sig_hist) > self.H and len(m) > self.H:
                x = self.sig_hist[-self.H - 1]
                yret = self._clip((m[-1] - m[-1 - self.H]) / (vol * math.sqrt(self.H)))
                self.Sxx = self.fdecay * self.Sxx + x * x
                self.Sxy = self.fdecay * self.Sxy + x * yret
            g = (self.Sxy + self.prior_g * self.prior_lam) / (self.Sxx + self.prior_lam)

            pred = g * self.sig
            if self.pred_var is None:
                self.pred_var = pred * pred + 1e-4
            else:
                self.pred_var = 0.99 * self.pred_var + 0.01 * pred * pred
            zp = pred / math.sqrt(self.pred_var + 1e-12)
            target = int(round(self.max_pos * math.tanh(0.8 * zp)))
            target = max(-self.max_pos, min(self.max_pos, target))

        orders = []
        diff = target - pos
        if abs(diff) >= 4:
            side = "buy" if diff > 0 else "sell"
            rem = abs(diff)
            k = 0
            while rem > 0 and k < 2:
                q = min(self.max_qty, rem)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                rem -= q
                k += 1
            pos_after = pos + (abs(diff) - rem) * (1 if diff > 0 else -1)
        else:
            pos_after = pos
            if diff > 0:
                orders.append({"side": "buy", "type": "limit", "price": self._rp(bb), "qty": int(diff)})
            elif diff < 0:
                orders.append({"side": "sell", "type": "limit", "price": self._rp(ba), "qty": int(-diff)})

        gap = target - pos_after
        bq = 2 + (2 if gap > 0 else 0)
        aq = 2 + (2 if gap < 0 else 0)
        if pos_after + bq <= self.max_pos and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit", "price": self._rp(bb), "qty": int(bq)})
        if pos_after - aq >= -self.max_pos and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit", "price": self._rp(ba), "qty": int(aq)})

        return orders[: self.max_orders]
