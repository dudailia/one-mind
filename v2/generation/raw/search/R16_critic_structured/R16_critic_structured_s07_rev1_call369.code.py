# Strategy: Fades the mid price's stretch away from its own ~300-step average mid (a proxy for the exchange's band reference price), normalized by 20-step volatility and pressed harder once 20-step momentum stalls, holding slowly resized contrarian positions for roughly 80-200 steps while ignoring order book depth and tape flow.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.hist_len = 300
        self.warmup = 40
        self.zs = 0.0
        self.alpha = 1.0 / 12.0
        self.ref_band = 0.05

    def _orders_for(self, diff):
        orders = []
        if diff == 0:
            return orders
        side = "buy" if diff > 0 else "sell"
        n = abs(diff)
        while n > 0 and len(orders) < self.max_orders:
            q = min(n, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            n -= q
        return orders

    def on_tick(self, obs: dict) -> list:
        try:
            mid = float(obs.get("mid", 0.0) or 0.0)
            if not (mid > 0 and math.isfinite(mid)):
                return []
            self.mids.append(mid)
            if len(self.mids) > self.hist_len:
                self.mids.pop(0)
            position = int(obs.get("position", 0) or 0)

            n = len(self.mids)
            if n < self.warmup:
                return []

            m = np.asarray(self.mids, dtype=float)
            anchor = float(np.mean(m))

            # long-horizon volatility: std of 20-step changes (fallback to scaled 1-step)
            lag = 20 if n > 60 else 5
            dl = m[lag:] - m[:-lag]
            vol_l = float(np.std(dl)) if dl.size > 5 else 0.0
            d1 = np.diff(m)
            vol1 = float(np.std(d1)) if d1.size > 2 else self.tick
            vol1 = max(vol1, 0.5 * self.tick)
            vol_l = max(vol_l, vol1 * math.sqrt(lag) * 0.5, self.tick)
            # scale to the horizon of the anchor deviation (~ half window)
            horizon_scale = math.sqrt(max(n / 2.0, 1.0) / lag)
            dev_vol = vol_l * horizon_scale

            dev = (mid - anchor) / max(dev_vol, 1e-9)
            dev = max(-4.0, min(4.0, dev))

            # momentum stall: has the 20-step move stopped pushing in the stretch direction?
            mom = (m[-1] - m[-1 - lag]) / max(vol_l, 1e-9)
            push = mom * (1.0 if dev >= 0 else -1.0)
            stall = 1.0 / (1.0 + math.exp(2.0 * (push - 0.3)))  # high when push weak/reversing

            # band proximity: deviation of mid from anchor as fraction of the 5% band
            band_frac = abs(mid - anchor) / max(anchor * self.ref_band, 1e-9)
            band_boost = 1.0 + 0.8 * max(0.0, min(1.0, (band_frac - 0.4) / 0.5))

            raw = -dev * (0.35 + 0.65 * stall) * band_boost
            raw = max(-3.0, min(3.0, raw))

            self.zs += self.alpha * (raw - self.zs)

            target = self.max_pos * math.tanh(1.1 * self.zs)
            target = int(round(max(-self.max_pos, min(self.max_pos, target))))
            diff = target - position
            return self._orders_for(diff)
        except Exception:
            return []
