# Strategy: Measures where recent trades printed relative to the current mid (volume- and recency-weighted, in spread units), smooths that into a slow normalized pressure signal, and steers the position toward a signal-following target in small steps over hundreds of steps, with 1-share dithering so it trades every step.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Signal state
        self.fast = 0.0          # short denoising EMA of the raw print-location signal
        self.slow = 0.0          # slow EMA -> sets the multi-hundred-step holding horizon
        self.var = 0.0           # running second moment of slow signal for normalization
        self.n = 0

        self.a_fast = 0.05
        self.a_slow = 1.0 / 350.0
        self.a_var = 1.0 / 1500.0

        self.warmup = 60
        self.step_size = 3       # max shares adjusted per step toward target
        self.dither_dir = 1

    def _raw_signal(self, obs, mid):
        prices = obs.get("trade_prices") or []
        vols = obs.get("trade_volumes") or []
        m = min(len(prices), len(vols))
        if m == 0:
            return 0.0
        p = np.asarray(prices[-m:], dtype=float)
        v = np.abs(np.asarray(vols[-m:], dtype=float))
        if not np.all(np.isfinite(p)) or not np.all(np.isfinite(v)):
            mask = np.isfinite(p) & np.isfinite(v)
            p = p[mask]
            v = v[mask]
            m = len(p)
            if m == 0:
                return 0.0

        spread = obs.get("spread", self.tick)
        try:
            spread = float(spread)
        except Exception:
            spread = self.tick
        if not math.isfinite(spread) or spread <= 0:
            spread = self.tick
        scale = max(spread, self.tick)

        # Where did trades print relative to current mid, in spread units
        x = np.clip((p - mid) / scale, -3.0, 3.0)
        # Recency weighting (newest trades matter most) times trade size
        w = v * np.linspace(0.2, 1.0, m)
        sw = float(np.sum(w))
        if sw <= 0:
            w = np.linspace(0.2, 1.0, m)
            sw = float(np.sum(w))
        return float(np.sum(w * x) / sw)

    def on_tick(self, obs: dict) -> list:
        try:
            mid = float(obs.get("mid", float("nan")))
        except Exception:
            return []
        if not math.isfinite(mid) or mid <= 0:
            return []

        try:
            pos = int(obs.get("position", 0))
        except Exception:
            pos = 0

        raw = self._raw_signal(obs, mid)
        if not math.isfinite(raw):
            raw = 0.0

        # Smooth
        self.fast += self.a_fast * (raw - self.fast)
        self.slow += self.a_slow * (self.fast - self.slow)
        if self.n == 0:
            self.var = self.slow * self.slow + 1e-6
        else:
            self.var += self.a_var * (self.slow * self.slow - self.var)
        self.n += 1

        # Normalized signal -> target position (follow direction of signal)
        if self.n < self.warmup:
            target = 0
        else:
            z = self.slow / math.sqrt(self.var + 1e-10)
            frac = max(-1.0, min(1.0, 0.6 * z))
            target = int(round(frac * 0.9 * self.max_pos))
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        if diff != 0:
            qty = min(abs(diff), self.step_size, self.max_qty)
            side = "buy" if diff > 0 else "sell"
        else:
            # Dither one share around target to keep trading continuously
            qty = 1
            side = "buy" if self.dither_dir > 0 else "sell"
            self.dither_dir = -self.dither_dir

        # Respect position limits
        if side == "buy":
            qty = min(qty, self.max_pos - pos)
        else:
            qty = min(qty, self.max_pos + pos)
        if qty <= 0:
            # At a limit: step back inward by one share instead
            if pos >= self.max_pos:
                side, qty = "sell", 1
            elif pos <= -self.max_pos:
                side, qty = "buy", 1
            else:
                return []

        return [{"side": side, "type": "market", "qty": int(qty)}]
