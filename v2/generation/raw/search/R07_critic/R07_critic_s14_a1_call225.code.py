# Strategy: Dominant-cycle phase trader that finds the strongest short-term price oscillation with a windowed FFT of detrended mids, fits its amplitude and phase by least squares, and positions for the cycle's projected quarter-period move, scaled by spectral concentration and fit quality.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.window = 128
        self.nfft = 512
        self.min_obs = 48
        self.mids = []
        self.last_pos = None
        self.idle = 0
        self.tgt_s = 0.0
        self.last_mid = None

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _compute_target(self):
        n = len(self.mids)
        if n < self.min_obs:
            return 0.0
        x = np.asarray(self.mids, dtype=float)
        t = np.arange(n, dtype=float)

        # Linear detrend
        A = np.vstack([t, np.ones(n)]).T
        coef, _, _, _ = np.linalg.lstsq(A, x, rcond=None)
        r = x - A @ coef

        # Windowed power spectrum
        win = np.hanning(n)
        spec = np.abs(np.fft.rfft(r * win, self.nfft)) ** 2
        freqs = np.fft.rfftfreq(self.nfft)
        fmin = max(1.0 / 64.0, 2.0 / n)
        fmax = 1.0 / 8.0
        band = (freqs >= fmin) & (freqs <= fmax)
        if not np.any(band):
            return 0.0
        bidx = np.nonzero(band)[0]
        bspec = spec[bidx]
        tot = float(bspec.sum())
        if tot <= 1e-18:
            return 0.0
        k = int(np.argmax(bspec))
        peak = bidx[k]
        conc = float(bspec[k]) / tot

        # Parabolic refinement of peak frequency
        f = float(freqs[peak])
        if 0 < peak < len(spec) - 1:
            a0, a1, a2 = spec[peak - 1], spec[peak], spec[peak + 1]
            den = a0 - 2.0 * a1 + a2
            if abs(den) > 1e-18:
                delta = 0.5 * (a0 - a2) / den
                if abs(delta) < 1.0:
                    f = f + delta * (freqs[1] - freqs[0])
        f = min(max(f, fmin), fmax)
        omega = 2.0 * math.pi * f
        P = 1.0 / f

        # Least-squares sine fit over ~2.5 periods
        L = int(min(n, max(int(2.5 * P), 40)))
        seg = x[-L:]
        tt = np.arange(L, dtype=float)
        c = np.cos(omega * tt)
        s = np.sin(omega * tt)
        D = np.vstack([np.ones(L), tt, c, s]).T
        sol, _, _, _ = np.linalg.lstsq(D, seg, rcond=None)
        resid = seg - D @ sol
        Dt = D[:, :2]
        solt, _, _, _ = np.linalg.lstsq(Dt, seg, rcond=None)
        resid_t = seg - Dt @ solt
        vt = float(np.var(resid_t))
        if vt <= 1e-18:
            return 0.0
        r2c = max(0.0, 1.0 - float(np.var(resid)) / vt)

        # Project cycle a quarter period ahead (cycle component only)
        h = max(1.0, P / 4.0)
        T = float(L - 1)
        a, b = sol[2], sol[3]
        pred = a * (math.cos(omega * (T + h)) - math.cos(omega * T)) + \
               b * (math.sin(omega * (T + h)) - math.sin(omega * T))

        d = np.diff(x[-64:])
        sig = float(np.std(d)) + 1e-9
        sig_h = sig * math.sqrt(h)

        conf = math.sqrt(min(1.0, conc * 3.0) * min(1.0, r2c * 3.0))
        z = pred / sig_h * conf
        if not math.isfinite(z):
            return 0.0
        return self.max_pos * math.tanh(0.9 * z)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = obs.get("mid")
        if mid is None or not math.isfinite(mid) or mid <= 0:
            tp = obs.get("trade_prices") or []
            mid = tp[-1] if tp else self.last_mid
        if mid is None:
            return []
        self.last_mid = mid
        self.mids.append(float(mid))
        if len(self.mids) > self.window:
            self.mids = self.mids[-self.window:]

        pos = int(obs.get("position", 0))
        if self.last_pos is not None and pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        raw = self._compute_target()
        self.tgt_s = 0.6 * self.tgt_s + 0.4 * raw
        tgt = int(round(max(-self.max_pos, min(self.max_pos, self.tgt_s))))
        diff = tgt - pos

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        orders = []

        if abs(diff) >= 2:
            side = "buy" if diff > 0 else "sell"
            rem = abs(diff)
            n_ord = 0
            while rem > 0 and n_ord < 2:
                q = min(rem, self.max_qty)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                rem -= q
                n_ord += 1
        elif self.idle >= 2:
            if diff != 0:
                side = "buy" if diff > 0 else "sell"
            elif pos != 0:
                side = "sell" if pos > 0 else "buy"
            else:
                side = "buy" if np.random.rand() < 0.5 else "sell"
            orders.append({"side": side, "type": "market", "qty": 1})
        elif diff != 0:
            if diff > 0 and best_bid is not None and best_bid > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._rp(best_bid), "qty": 2})
            elif diff < 0 and best_ask is not None and best_ask > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._rp(best_ask), "qty": 2})

        return orders[: self.max_orders]
