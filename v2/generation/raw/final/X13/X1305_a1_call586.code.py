# Strategy: Medium-horizon trend follower that goes with (not against) the mid price's 40-vs-120-step EMA crossover, volatility-normalised into a smooth tanh target, and steps inventory toward it every tick with small market orders, ignoring book depth and trade-flow signs.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.fast_n = 40.0
        self.slow_n = 120.0
        self.vol_n = 60.0
        self.a_fast = 2.0 / (self.fast_n + 1.0)
        self.a_slow = 2.0 / (self.slow_n + 1.0)
        self.a_vol = 2.0 / (self.vol_n + 1.0)

        self.ema_fast = None
        self.ema_slow = None
        self.var = None
        self.last_mid = None

        self.target_cap = int(0.7 * self.max_pos)
        self.last_pos = None
        self.idle = 0
        self.n = 0

    def _clip_qty(self, side, qty, pos):
        if side == "buy":
            room = self.max_pos - pos
        else:
            room = self.max_pos + pos
        return int(max(0, min(qty, self.max_qty, room)))

    def on_tick(self, obs: dict) -> list:
        try:
            mid = float(obs.get("mid", 0.0))
            pos = int(obs.get("position", 0))
            if not (mid > 0) or math.isnan(mid):
                bb = obs.get("best_bid")
                ba = obs.get("best_ask")
                if bb and ba and bb > 0 and ba > 0:
                    mid = 0.5 * (float(bb) + float(ba))
                else:
                    return []

            # Update EMAs and volatility
            if self.ema_fast is None:
                self.ema_fast = mid
                self.ema_slow = mid
                self.var = (2.0 * self.tick) ** 2
                self.last_mid = mid
            else:
                r = mid - self.last_mid
                self.last_mid = mid
                self.var = (1.0 - self.a_vol) * self.var + self.a_vol * r * r
                self.ema_fast += self.a_fast * (mid - self.ema_fast)
                self.ema_slow += self.a_slow * (mid - self.ema_slow)
            self.n += 1

            sigma = math.sqrt(max(self.var, self.tick * self.tick * 0.25))
            # Normalise the crossover gap by expected drift noise over the fast horizon
            gap = self.ema_fast - self.ema_slow
            z = gap / (sigma * math.sqrt(self.fast_n * 0.5))
            # Ramp in confidence during warm-up
            warm = min(1.0, self.n / self.slow_n)
            signal = math.tanh(1.2 * z) * warm

            target = int(round(self.target_cap * signal))
            target = max(-self.max_pos, min(self.max_pos, target))

            # Track idleness
            if self.last_pos is not None and pos == self.last_pos:
                self.idle += 1
            else:
                self.idle = 0
            self.last_pos = pos

            orders = []
            diff = target - pos
            if abs(diff) >= 2:
                # Step toward the target, bigger steps when further away
                step = int(math.ceil(abs(diff) * 0.35))
                step = max(1, min(step, self.max_qty))
                side = "buy" if diff > 0 else "sell"
                q = self._clip_qty(side, step, pos)
                if q > 0:
                    orders.append({"side": side, "type": "market", "qty": q})
            elif self.idle >= 2:
                # Keep active: nudge position by one share around the target,
                # leaning in the trend direction
                if diff > 0:
                    side = "buy"
                elif diff < 0:
                    side = "sell"
                else:
                    side = "buy" if signal >= 0 else "sell"
                    if pos >= self.max_pos:
                        side = "sell"
                    elif pos <= -self.max_pos:
                        side = "buy"
                    # alternate around target to avoid drifting
                    if (self.n // 3) % 2 == 1:
                        side = "sell" if side == "buy" else "buy"
                q = self._clip_qty(side, 1, pos)
                if q == 0:
                    side = "sell" if side == "buy" else "buy"
                    q = self._clip_qty(side, 1, pos)
                if q > 0:
                    orders.append({"side": side, "type": "market", "qty": q})

            return orders[: self.max_orders]
        except Exception:
            return []
