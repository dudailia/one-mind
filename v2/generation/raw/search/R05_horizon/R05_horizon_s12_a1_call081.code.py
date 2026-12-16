# Strategy: Slow EMA-trend plus order-flow signal sets a smoothed target position held for hundreds of steps, approached in small 1-3 share increments with a small triangle-wave dither and idle-forcing to keep trading continuously.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Slow trend filters (timescale of several hundred steps)
        self.a_fast = 2.0 / (200.0 + 1.0)
        self.a_slow = 2.0 / (800.0 + 1.0)
        self.a_var = 1.0 / 500.0
        self.a_flow = 1.0 / 300.0
        self.a_target = 1.0 / 120.0

        self.ema_fast = None
        self.ema_slow = None
        self.var = None
        self.last_mid = None

        self.flow = 0.0
        self.flow_abs = 1e-9

        self.target_s = 0.0
        self.regime = 0.0  # hysteresis-held direction

        self.last_pos = 0
        self.idle = 0
        self.dither_seq = [0, 1, 2, 1, 0, -1, -2, -1]

    def _rp(self, p):
        t = self.tick
        return round(round(p / t) * t, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        mid = obs.get("mid")

        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []

        if mid is None or not np.isfinite(mid) or mid <= 0:
            if best_bid and best_ask and best_bid > 0 and best_ask > 0:
                mid = 0.5 * (best_bid + best_ask)
            elif tp:
                mid = float(tp[-1])
            else:
                return []
        mid = float(mid)

        # ---- idle tracking ----
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # ---- update slow trend estimates ----
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
            self.var = (mid * 0.0005) ** 2
            self.last_mid = mid
        else:
            d = mid - self.last_mid
            self.last_mid = mid
            self.var = (1 - self.a_var) * self.var + self.a_var * d * d
            self.ema_fast += self.a_fast * (mid - self.ema_fast)
            self.ema_slow += self.a_slow * (mid - self.ema_slow)

        sd = math.sqrt(max(self.var, 1e-12))
        # Normalize EMA gap by volatility over the relevant horizon
        trend_z = (self.ema_fast - self.ema_slow) / (sd * math.sqrt(300.0) + 1e-9)

        # ---- slow order-flow imbalance ----
        if tv:
            recent = tv[-10:]
            f = float(np.sum(recent))
        else:
            f = 0.0
        self.flow = (1 - self.a_flow) * self.flow + self.a_flow * f
        self.flow_abs = (1 - self.a_flow) * self.flow_abs + self.a_flow * abs(f)
        flow_z = self.flow / (self.flow_abs + 1e-9)

        # Warmup weighting: trust trend more as history accumulates
        w = min(1.0, step / 400.0)
        signal = w * (1.6 * trend_z) + 0.4 * flow_z

        # Hysteresis on direction so regimes last hundreds of steps
        if self.regime >= 0 and signal < -0.35:
            self.regime = -1.0
        elif self.regime <= 0 and signal > 0.35:
            self.regime = 1.0
        mag = math.tanh(abs(signal))
        raw_target = self.max_pos * 0.9 * self.regime * max(mag, 0.25 if self.regime != 0 else 0.0)

        # Smooth target -> position changes gradually
        self.target_s += self.a_target * (raw_target - self.target_s)

        # ---- small dither to stay active without changing net exposure ----
        dither = self.dither_seq[step % len(self.dither_seq)]
        desired = int(round(self.target_s + dither))
        desired = max(-self.max_pos, min(self.max_pos, desired))
        diff = desired - pos

        if diff == 0 and self.idle >= 2:
            if self.target_s > pos + 0.5:
                diff = 1
            elif self.target_s < pos - 0.5:
                diff = -1
            else:
                diff = 1 if pos < self.max_pos and (step // 8) % 2 == 0 else -1
                if pos - 1 < -self.max_pos:
                    diff = 1

        if diff == 0:
            return []

        qty = min(abs(diff), 3, self.max_qty)
        side = "buy" if diff > 0 else "sell"
        if side == "buy":
            qty = min(qty, self.max_pos - pos)
        else:
            qty = min(qty, self.max_pos + pos)
        if qty <= 0:
            return []

        have_book = (best_bid is not None and best_ask is not None
                     and best_bid > 0 and best_ask > 0 and best_ask > best_bid)

        aggressive = self.idle >= 2 or abs(diff) >= 5

        if not have_book:
            return [{"side": side, "type": "market", "qty": int(qty)}]

        spread = best_ask - best_bid
        if aggressive:
            # Marketable limit at the opposite touch (one level deeper if thin)
            if side == "buy":
                px = best_ask
                if asks and asks[0][1] < qty and len(asks) > 1:
                    px = asks[1][0]
            else:
                px = best_bid
                if bids and bids[0][1] < qty and len(bids) > 1:
                    px = bids[1][0]
            return [{"side": side, "type": "limit", "price": self._rp(px), "qty": int(qty)}]

        # Passive: join or improve the touch by one tick if spread allows
        if side == "buy":
            px = best_bid + self.tick if spread > 2 * self.tick + 1e-9 else best_bid
        else:
            px = best_ask - self.tick if spread > 2 * self.tick + 1e-9 else best_ask
        return [{"side": side, "type": "limit", "price": self._rp(px), "qty": int(qty)}]
