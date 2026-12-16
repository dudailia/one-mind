# Strategy: Fades a slow-moving, recency-weighted buyer/seller trade-sign imbalance signal by steering inventory against it over roughly 50-300 steps, executing with a mix of passive quotes and small market orders plus a gentle dither so the position changes frequently.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Signal state: slow EMA of trade-sign imbalance (half-life ~70 steps)
        self.alpha = 1.0 / 100.0
        self.ema = 0.0
        # Running mean/variance of the EMA for normalization
        self.m_alpha = 1.0 / 1500.0
        self.v_alpha = 1.0 / 600.0
        self.mean = 0.0
        self.var = 0.01
        self.n = 0

        # Activity tracking
        self.last_pos = None
        self.last_change_step = 0
        self.nudge_dir = 1

    def _round_px(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))

        # ---- Track position changes for the activity requirement ----
        if self.last_pos is None:
            self.last_pos = pos
            self.last_change_step = step
        elif pos != self.last_pos:
            self.last_change_step = step
            self.last_pos = pos
        idle = step - self.last_change_step

        # ---- Signal: recency-weighted signed-volume imbalance ----
        vols = obs.get("trade_volumes") or []
        imb = 0.0
        if len(vols) > 0:
            v = np.asarray(vols, dtype=float)
            v = v[np.isfinite(v)]
            if v.size > 0:
                w = np.linspace(0.4, 1.0, v.size)
                denom = float(np.sum(w * np.abs(v)))
                if denom > 1e-9:
                    imb = float(np.sum(w * v)) / denom
        self.ema += self.alpha * (imb - self.ema)
        self.n += 1
        self.mean += self.m_alpha * (self.ema - self.mean)
        dev = self.ema - self.mean
        self.var += self.v_alpha * (dev * dev - self.var)
        sd = math.sqrt(max(self.var, 1e-6))
        z = dev / sd
        # Warm-up damping
        warm = min(1.0, self.n / 150.0)
        z *= warm

        # ---- Fade: position opposite to the signal ----
        cap = self.max_pos - 6
        target = -cap * math.tanh(z / 1.8)
        # Small deterministic dither keeps inventory moving every few steps
        dither = 3.0 * math.sin(2.0 * math.pi * step / 9.0)
        target = int(round(target + dither))
        target = max(-self.max_pos, min(self.max_pos, target))

        gap = target - pos
        if gap == 0 and idle >= 2:
            # Force a 1-share nudge, preferring the direction toward flat
            if pos > 0:
                gap = -1
            elif pos < 0:
                gap = 1
            else:
                gap = self.nudge_dir
                self.nudge_dir = -self.nudge_dir
        if gap == 0:
            return []

        side = "buy" if gap > 0 else "sell"
        need = min(abs(gap), self.max_qty)

        # ---- Book info ----
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        valid_book = (
            bid is not None and ask is not None
            and isinstance(bid, (int, float)) and isinstance(ask, (int, float))
            and math.isfinite(bid) and math.isfinite(ask) and ask > bid > 0
        )

        orders = []
        if not valid_book:
            orders.append({"side": side, "type": "market", "qty": int(need)})
            return orders

        # Aggression: large gaps or idleness -> take liquidity for part of it
        if abs(gap) >= 6 or idle >= 2:
            mkt_qty = min(need, max(1, abs(gap) // 3)) if abs(gap) >= 6 else min(need, 2)
            mkt_qty = int(max(1, min(mkt_qty, 6)))
        else:
            mkt_qty = 0

        if mkt_qty > 0:
            orders.append({"side": side, "type": "market", "qty": mkt_qty})

        rest = int(need - mkt_qty)
        if rest > 0:
            spread = ask - bid
            if side == "buy":
                px = bid + self.tick if spread > 1.5 * self.tick else bid
                px = min(px, ask - self.tick) if spread > 1.5 * self.tick else px
            else:
                px = ask - self.tick if spread > 1.5 * self.tick else ask
                px = max(px, bid + self.tick) if spread > 1.5 * self.tick else px
            orders.append({"side": side, "type": "limit",
                           "price": float(self._round_px(px)), "qty": rest})

        return orders[: self.max_orders]
