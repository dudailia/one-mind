# Strategy: Reads the serial-correlation regime of mid-price returns (a rolling ~120-step variance ratio of 8-step vs 1-step mid changes) and FOLLOWS the recent ~30-step normalized mid move when returns are trending (ratio > 1) but FADES it when they are mean-reverting (ratio < 1), continuously resizing positions held for roughly 30-80 steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.hist_len = 200
        self.vr_window = 120
        self.k = 8
        self.move_len = 30
        self.regime_ema = 0.0
        self.target_ema = 0.0

    def _variance_ratio(self, m):
        n = min(len(m) - 1, self.vr_window)
        if n < 24:
            return None
        seg = m[-(n + 1):]
        r1 = np.diff(seg)
        v1 = float(np.var(r1))
        if v1 <= 1e-12:
            return None
        k = self.k
        rk = seg[k:] - seg[:-k]
        vk = float(np.var(rk))
        return vk / (k * v1), math.sqrt(v1)

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0))
        bb = float(obs.get("best_bid", mid))
        ba = float(obs.get("best_ask", mid))
        pos = int(obs.get("position", 0))
        if not (mid > 0 and math.isfinite(mid)):
            return []
        self.mids.append(mid)
        if len(self.mids) > self.hist_len:
            self.mids = self.mids[-self.hist_len:]
        m = np.asarray(self.mids, dtype=float)

        res = self._variance_ratio(m)
        if res is None:
            return []
        vr, sig1 = res

        # Regime: >0 trending (follow), <0 mean-reverting (fade)
        raw_regime = max(-1.0, min(1.0, (vr - 1.0) * 2.5))
        self.regime_ema = 0.9 * self.regime_ema + 0.1 * raw_regime

        L = min(self.move_len, len(m) - 1)
        move = (m[-1] - m[-1 - L]) / (sig1 * math.sqrt(L) + 1e-12)
        direction = math.tanh(0.8 * move)

        raw_target = self.max_pos * self.regime_ema * direction * 1.6
        raw_target = max(-self.max_pos, min(self.max_pos, raw_target))
        # light smoothing -> holding periods of tens of steps, still resized often
        self.target_ema = 0.85 * self.target_ema + 0.15 * raw_target
        target = int(round(self.target_ema))
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        orders = []
        if diff == 0:
            return orders

        side = "buy" if diff > 0 else "sell"
        need = abs(diff)
        if need >= 4:
            # aggressive rebalance for the bulk, split into allowed chunks
            n_orders = 0
            while need > 0 and n_orders < self.max_orders - 1:
                q = min(self.max_qty, need)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                need -= q
                n_orders += 1
        else:
            # small adjustments: rest passively at the touch
            if side == "buy":
                px = round(bb / self.tick) * self.tick if bb > 0 else mid - self.tick
            else:
                px = round(ba / self.tick) * self.tick if ba > 0 else mid + self.tick
            orders.append({"side": side, "type": "limit",
                           "price": round(px, 2), "qty": int(need)})
        return orders
