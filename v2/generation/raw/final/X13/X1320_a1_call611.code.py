# Strategy: Spectral cycle-phase trader that finds the dominant 5-32 step oscillations in the detrended log-mid with an FFT, fits their amplitude and phase by least squares, extrapolates the cycle a few steps ahead, and steers inventory toward a target scaled by the predicted move and by how much of the price variance the cycles explain.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.N = 64          # analysis window
        self.min_len = 32    # warm-up length
        self.h = 3           # extrapolation horizon (steps)
        self.n_cycles = 2    # number of dominant cycles fitted
        self.hist = []
        self.last_mid = None
        self.prev_target = 0.0

    def _signal(self):
        x = np.asarray(self.hist[-self.N:], dtype=float)
        n = x.size
        t = np.arange(n, dtype=float)
        tm = t.mean()
        xm = x.mean()
        denom = ((t - tm) ** 2).sum()
        slope = ((t - tm) * (x - xm)).sum() / denom if denom > 0 else 0.0
        r = x - (xm + slope * (t - tm))

        d = np.diff(x)
        sd = float(d.std()) if d.size > 1 else 0.0
        if sd <= 1e-12:
            return 0.0, 0.0

        var_r = float(r.var())
        if var_r <= 1e-18:
            return 0.0, 0.0

        w = np.hanning(n)
        F = np.fft.rfft(r * w)
        P = np.abs(F) ** 2
        k_lo = 2
        k_hi = max(k_lo + 1, n // 5)
        k_hi = min(k_hi, P.size - 1)
        if k_hi <= k_lo:
            return 0.0, 0.0
        band = P[k_lo:k_hi + 1]
        order = np.argsort(band)[::-1][: self.n_cycles]
        ks = [int(k_lo + i) for i in order]

        cols = []
        for k in ks:
            f = 2.0 * math.pi * k / n
            cols.append(np.cos(f * t))
            cols.append(np.sin(f * t))
        A = np.column_stack(cols)
        coef, _, _, _ = np.linalg.lstsq(A, r, rcond=None)
        fitted = A @ coef
        r2 = 1.0 - float((r - fitted).var()) / var_r
        r2 = max(0.0, min(1.0, r2))

        t_now = n - 1.0
        t_fut = n - 1.0 + self.h
        now_v = 0.0
        fut_v = 0.0
        for j, k in enumerate(ks):
            f = 2.0 * math.pi * k / n
            a = coef[2 * j]
            b = coef[2 * j + 1]
            now_v += a * math.cos(f * t_now) + b * math.sin(f * t_now)
            fut_v += a * math.cos(f * t_fut) + b * math.sin(f * t_fut)
        dpred = fut_v - now_v
        sig = dpred / (sd * math.sqrt(self.h))
        strength = min(1.0, max(0.0, (r2 - 0.15) / 0.5))
        return sig, strength

    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            mid = obs.get("mid")
            bb = obs.get("best_bid")
            ba = obs.get("best_ask")
            if mid is None or not (mid > 0) or math.isnan(mid):
                if bb and ba and bb > 0 and ba > 0:
                    mid = 0.5 * (bb + ba)
                else:
                    mid = self.last_mid
            if mid is None or mid <= 0:
                return []
            self.last_mid = mid
            self.hist.append(math.log(mid))
            if len(self.hist) > self.N + 5:
                self.hist = self.hist[-(self.N + 5):]

            pos = int(obs.get("position", 0))

            if len(self.hist) >= self.min_len:
                sig, strength = self._signal()
                raw = self.max_pos * math.tanh(1.2 * sig) * strength
            else:
                raw = 0.0
            target = 0.6 * raw + 0.4 * self.prev_target
            self.prev_target = target
            target = int(round(max(-self.max_pos, min(self.max_pos, target))))

            diff = target - pos
            mkt_side = None
            if abs(diff) >= 1:
                qty = min(self.max_qty, abs(diff))
                mkt_side = "buy" if diff > 0 else "sell"
                orders.append({"side": mkt_side, "type": "market", "qty": int(qty)})

            # Small passive quotes at the touch keep inventory turning over;
            # any fills are absorbed by next step's target tracking.
            if bb and ba and bb > 0 and ba > bb:
                pq = 2
                if mkt_side != "sell" and pos + pq <= self.max_pos and len(orders) < self.max_orders:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(bb, 2), "qty": pq})
                if mkt_side != "buy" and pos - pq >= -self.max_pos and len(orders) < self.max_orders:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(ba, 2), "qty": pq})
        except Exception:
            return []
        return orders
