# Strategy: Holds a slow trend-following target position (EMA crossover on mid, ~150 vs ~600 steps, vol-normalized and blended with smoothed order flow) for hundreds to over a thousand steps, moving toward it in 1-2 share increments and adding a small triangle-wave dither so the position changes on most steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Slow signal state
        self.a_fast = 2.0 / (150 + 1)
        self.a_slow = 2.0 / (600 + 1)
        self.a_vol = 2.0 / (400 + 1)
        self.a_flow = 2.0 / (300 + 1)
        self.ema_fast = None
        self.ema_slow = None
        self.var = None
        self.flow = 0.0
        self.flow_var = 1.0
        self.last_mid = None

        # Target with hysteresis
        self.target = 0.0
        self.hyst = 6.0
        self.warmup = 200

        # Execution state
        self.step_size = 2
        self.dither = [0, 1, 2, 1, 0, -1, -2, -1]
        self.last_pos = 0
        self.last_change_step = 0

    def _update_signals(self, obs):
        mid = float(obs["mid"])
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
            self.var = (mid * 1e-4) ** 2
            self.last_mid = mid
        else:
            r = mid - self.last_mid
            self.last_mid = mid
            self.var += self.a_vol * (r * r - self.var)
            self.ema_fast += self.a_fast * (mid - self.ema_fast)
            self.ema_slow += self.a_slow * (mid - self.ema_slow)

        vols = obs.get("trade_volumes") or []
        f = float(np.sum(vols[-20:])) if len(vols) > 0 else 0.0
        self.flow += self.a_flow * (f - self.flow)
        self.flow_var += self.a_flow * (f * f - self.flow_var)

    def _raw_target(self, step):
        if step < self.warmup:
            return 0.0
        sigma = math.sqrt(max(self.var, 1e-12))
        # Expected scale of EMA gap under random walk ~ sigma * sqrt(span)
        trend = (self.ema_fast - self.ema_slow) / (sigma * math.sqrt(300.0) + 1e-12)
        flow_z = self.flow / (math.sqrt(max(self.flow_var, 1e-9)) + 1e-9)
        sig = 0.8 * trend + 0.4 * flow_z
        return 0.9 * self.max_pos * math.tanh(sig / 1.2)

    def on_tick(self, obs: dict) -> list:
        try:
            step = int(obs.get("step", 0))
            pos = int(obs.get("position", 0))
            mid = obs.get("mid")
            if mid is None or not math.isfinite(float(mid)):
                return []

            self._update_signals(obs)

            if pos != self.last_pos:
                self.last_change_step = step
                self.last_pos = pos

            raw = self._raw_target(step)
            if abs(raw - self.target) > self.hyst:
                self.target = raw

            d = self.dither[step % len(self.dither)]
            desired = int(round(self.target)) + d
            desired = max(-self.max_pos, min(self.max_pos, desired))
            delta = desired - pos

            idle = step - self.last_change_step
            if delta == 0:
                if idle >= 2:
                    # Force activity: nudge one share toward the target side
                    delta = 1 if self.target >= pos else -1
                    if abs(pos + delta) > self.max_pos:
                        delta = -delta
                else:
                    return []

            side = "buy" if delta > 0 else "sell"
            qty = min(abs(delta), self.step_size, self.max_qty)
            if qty <= 0:
                return []

            best_bid = obs.get("best_bid")
            best_ask = obs.get("best_ask")
            have_book = (
                best_bid is not None and best_ask is not None
                and math.isfinite(float(best_bid)) and math.isfinite(float(best_ask))
                and float(best_ask) > float(best_bid)
            )

            # Cross the spread if we have not traded recently or the target gap is large
            urgent = idle >= 2 or abs(self.target - pos) > 25 or not have_book
            if urgent:
                return [{"side": side, "type": "market", "qty": int(qty)}]

            bb = float(best_bid)
            ba = float(best_ask)
            spread = ba - bb
            if side == "buy":
                px = bb + self.tick if spread > 1.5 * self.tick else bb
                px = min(px, ba - self.tick) if spread > 1.5 * self.tick else px
            else:
                px = ba - self.tick if spread > 1.5 * self.tick else ba
                px = max(px, bb + self.tick) if spread > 1.5 * self.tick else px
            px = round(round(px / self.tick) * self.tick, 2)
            return [{"side": side, "type": "limit", "price": float(px), "qty": int(qty)}]
        except Exception:
            return []
