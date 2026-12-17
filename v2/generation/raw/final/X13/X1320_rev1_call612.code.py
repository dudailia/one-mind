# Strategy: Slow spectral cycle-phase trader that detrends a 160-step log-mid window, uses an FFT to find the dominant 20-80 step oscillations, fits their amplitude and phase by least squares, extrapolates the cycle 10 steps ahead, and smoothly steers inventory toward a target scaled by the predicted move and the fraction of variance the cycles explain.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.N = 160          # analysis window (steps)
        self.min_len = 96     # warm-up length
        self.h = 10           # extrapolation horizon (steps)
        self.n_cycles = 2     # number of dominant cycles fitted
        self.p_min = 20.0     # shortest cycle period considered
        self.p_max = 80.0     # longest cycle period considered
        self.alpha = 0.2      # target smoothing weight on new value
        self.hist = []
        self.last_mid = None
        self.prev_target = 0.0
        self.last_sig = 0.0
        self.last_strength = 0.0

    def _signal(self):
        x = np.asarray(self.hist[-self.N:], dtype=float)
        n = x.size
        t = np.arange(n, dtype=float)
        tm = t.mean()
        xm = x.mean()
        denom = float(((t - tm) ** 2).sum())
        slope = float(((t - tm) * (x - xm)).sum()) / denom if denom > 0 else 0.0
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
        k_lo = max(1, int(math.ceil(n / self.p_max)))
        k_hi = int(math.floor(n / self.p_min))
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
            a = float(coef[2 * j])
            b = float(coef[2 * j + 1])
            now_v += a * math.cos(f * t_now) + b * math.sin(f * t_now)
            fut_v += a * math.cos(f * t_fut) + b * math.sin(f * t_fut)
        dpred = fut_v - now_v
        sig = dpred / (sd * math.sqrt(self.h))
        # Floor on strength keeps the strategy engaged; cycles that explain
        # more of the detrended variance earn more conviction.
        strength = 0.35 + 0.65 * min(1.0, max(0.0, (r2 - 0.2) / 0.5))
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
            step = int(obs.get("step", 0))

            if len(self.hist) >= self.min_len:
                # Re-estimate every other step; cycles change slowly.
                if step % 2 == 0 or self.last_strength == 0.0:
                    self.last_sig, self.last_strength = self._signal()
                raw = self.max_pos * math.tanh(1.0 * self.last_sig) * self.last_strength
            else:
                raw = 0.0

            target = self.alpha * raw + (1.0 - self.alpha) * self.prev_target
            self.prev_target = target
            target = int(round(max(-self.max_pos, min(self.max_pos, target))))

            diff = target - pos
            if abs(diff) >= 1:
                side = "buy" if diff > 0 else "sell"
                big = abs(diff)
                if big >= 4:
                    # Larger gaps: take liquidity for most of the move.
                    qty = min(self.max_qty, big)
                    orders.append({"side": side, "type": "market", "qty": int(qty)})
                else:
                    # Small gaps: take one share, work the rest passively at the touch.
                    orders.append({"side": side, "type": "market", "qty": 1})
                    rest = big - 1
                    if rest > 0 and bb and ba and bb > 0 and ba > bb:
                        px = bb if side == "buy" else ba
                        orders.append({"side": side, "type": "limit",
                                       "price": round(px, 2), "qty": int(rest)})
            orders = orders[: self.max_orders]
        except Exception:
            return []
        return orders
