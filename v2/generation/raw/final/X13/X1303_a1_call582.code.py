# Strategy: Medium-horizon trend follower that rides volatility-normalised fast/slow EMA crossovers of the mid confirmed by a trade-price channel breakout, stepping inventory toward a momentum-proportional target with market orders and keeping a small activity pulse so it never sits idle.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Medium timescale: between strategy 1 (very short) and strategy 2 (~200 steps)
        self.fast_a = 2.0 / (12 + 1)
        self.slow_a = 2.0 / (45 + 1)
        self.vol_a = 2.0 / (60 + 1)
        self.sig_a = 2.0 / (4 + 1)

        self.ema_fast = None
        self.ema_slow = None
        self.prev_mid = None
        self.var = None
        self.sig_smooth = 0.0

        self.last_pos = 0
        self.idle_steps = 0
        self.pulse_dir = 1

    def _breakout(self, prices, mid):
        # Position of mid within the recent trade-price channel, in [-1, 1]
        if prices is None or len(prices) < 10:
            return 0.0
        arr = np.asarray(prices[-40:], dtype=float)
        hi = float(np.max(arr))
        lo = float(np.min(arr))
        rng = hi - lo
        if rng <= 1e-9:
            return 0.0
        x = 2.0 * (mid - lo) / rng - 1.0
        return max(-1.0, min(1.0, x))

    def on_tick(self, obs: dict) -> list:
        try:
            mid = float(obs.get("mid", 0.0))
            bb = obs.get("best_bid")
            ba = obs.get("best_ask")
            if (not math.isfinite(mid)) or mid <= 0:
                if bb and ba:
                    mid = 0.5 * (float(bb) + float(ba))
                else:
                    return []
            pos = int(obs.get("position", 0))

            # Activity tracking
            if pos != self.last_pos:
                self.idle_steps = 0
            else:
                self.idle_steps += 1
            self.last_pos = pos

            # Update EMAs and volatility
            if self.ema_fast is None:
                self.ema_fast = mid
                self.ema_slow = mid
                self.prev_mid = mid
                self.var = (self.tick * 2.0) ** 2
            else:
                d = mid - self.prev_mid
                self.prev_mid = mid
                self.var = (1 - self.vol_a) * self.var + self.vol_a * d * d
                self.ema_fast += self.fast_a * (mid - self.ema_fast)
                self.ema_slow += self.slow_a * (mid - self.ema_slow)

            sigma = math.sqrt(max(self.var, (self.tick * 0.5) ** 2))
            # Crossover gap normalised by per-step vol scaled to the horizon gap
            raw = (self.ema_fast - self.ema_slow) / (sigma * math.sqrt(15.0))
            trend = math.tanh(0.9 * raw)

            brk = self._breakout(obs.get("trade_prices", []), mid)
            # Breakout confirms trend: amplify when aligned, damp when opposed
            if trend * brk > 0:
                combo = trend * (0.7 + 0.5 * abs(brk))
            else:
                combo = trend * (0.7 - 0.4 * abs(brk))
            combo = max(-1.0, min(1.0, combo))

            self.sig_smooth += self.sig_a * (combo - self.sig_smooth)
            target = int(round(self.max_pos * self.sig_smooth))
            target = max(-self.max_pos, min(self.max_pos, target))

            diff = target - pos
            orders = []

            if abs(diff) >= 1:
                qty = min(self.max_qty, abs(diff))
                # Larger steps when far from target, smaller when close
                if abs(diff) < 4:
                    qty = abs(diff)
                side = "buy" if diff > 0 else "sell"
                orders.append({"side": side, "type": "market", "qty": int(qty)})
            elif self.idle_steps >= 2:
                # Activity pulse: alternate a single share around the target
                side = "buy" if self.pulse_dir > 0 else "sell"
                if pos >= self.max_pos:
                    side = "sell"
                elif pos <= -self.max_pos:
                    side = "buy"
                self.pulse_dir = -1 if side == "buy" else 1
                orders.append({"side": side, "type": "market", "qty": 1})

            return orders[: self.max_orders]
        except Exception:
            return []
