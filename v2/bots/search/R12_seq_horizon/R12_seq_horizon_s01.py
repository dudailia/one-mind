# Strategy: Slow trend-plus-order-flow tracker that sets a target position from long-horizon EMA momentum and persistent signed trade flow, then moves toward it in small 1-3 share steps over hundreds of steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Long-horizon state
        self.ema_fast = None       # ~150-step EMA of mid
        self.ema_slow = None       # ~700-step EMA of mid
        self.a_fast = 2.0 / (150 + 1)
        self.a_slow = 2.0 / (700 + 1)
        self.var_ret = None        # EMA of squared 1-step mid changes
        self.a_var = 2.0 / (400 + 1)
        self.prev_mid = None

        self.flow_ema = 0.0        # slow EMA of mean signed trade flow
        self.flow_abs = 1e-9
        self.a_flow = 2.0 / (350 + 1)

        self.target = 0
        self.last_pos = 0
        self.idle = 0
        self.wobble = 1
        self.n = 0

    def _clip(self, x, lo, hi):
        return lo if x < lo else (hi if x > hi else x)

    def on_tick(self, obs: dict) -> list:
        self.n += 1
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))

        if mid is None or not (mid == mid) or mid <= 0:
            if bb and ba and bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            else:
                tp = obs.get("trade_prices") or []
                if not tp:
                    return []
                mid = float(tp[-1])
        if not bb or bb <= 0:
            bb = mid - self.tick
        if not ba or ba <= 0:
            ba = mid + self.tick

        # Track fills / idleness
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # Update slow trend state
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
            self.prev_mid = mid
            self.var_ret = (self.tick * 2) ** 2
        else:
            r = mid - self.prev_mid
            self.prev_mid = mid
            self.var_ret += self.a_var * (r * r - self.var_ret)
            self.ema_fast += self.a_fast * (mid - self.ema_fast)
            self.ema_slow += self.a_slow * (mid - self.ema_slow)

        # Update persistent order flow state
        vols = obs.get("trade_volumes") or []
        if len(vols) > 0:
            v = np.asarray(vols, dtype=float)
            f = float(v.mean())
            fa = float(np.abs(v).mean())
        else:
            f, fa = 0.0, 0.0
        self.flow_ema += self.a_flow * (f - self.flow_ema)
        self.flow_abs += self.a_flow * (fa - self.flow_abs)

        # Composite signal
        sigma = math.sqrt(max(self.var_ret, 1e-12))
        trend_z = (self.ema_fast - self.ema_slow) / (sigma * math.sqrt(250.0) + 1e-12)
        flow_z = self.flow_ema / (self.flow_abs + 1e-9)
        warm = min(1.0, self.n / 300.0)
        signal = warm * (0.65 * self._clip(trend_z, -3, 3) + 0.35 * 3.0 * self._clip(flow_z, -1, 1))

        raw = self.max_pos * math.tanh(0.8 * signal)
        raw = int(round(raw / 5.0)) * 5
        # Hysteresis: only re-target on meaningful changes -> long holds
        if abs(raw - self.target) >= 15 or (raw == 0 and abs(self.target) <= 10):
            self.target = raw
        self.target = int(self._clip(self.target, -self.max_pos, self.max_pos))

        orders = []
        diff = self.target - pos

        if abs(diff) >= 1:
            step = min(abs(diff), 3 if abs(diff) > 20 else 2 if abs(diff) > 6 else 1)
            step = min(step, self.max_qty)
            if diff > 0:
                if abs(diff) > 15 or self.idle >= 2:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(ba, 2), "qty": step})
                else:
                    px = round(min(bb + self.tick, ba - self.tick), 2) if ba - bb > 1.5 * self.tick else round(bb, 2)
                    orders.append({"side": "buy", "type": "limit", "price": px, "qty": step})
            else:
                if abs(diff) > 15 or self.idle >= 2:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(bb, 2), "qty": step})
                else:
                    px = round(max(ba - self.tick, bb + self.tick), 2) if ba - bb > 1.5 * self.tick else round(ba, 2)
                    orders.append({"side": "sell", "type": "limit", "price": px, "qty": step})
        else:
            # At target: small size adjustments around it to stay active
            if self.idle >= 2:
                side = "buy" if self.wobble > 0 else "sell"
                if side == "buy" and pos + 1 > self.max_pos:
                    side = "sell"
                if side == "sell" and pos - 1 < -self.max_pos:
                    side = "buy"
                px = ba if side == "buy" else bb
                orders.append({"side": side, "type": "limit", "price": round(px, 2), "qty": 1})
                self.wobble = -self.wobble
            else:
                # Passive one-lot quotes on both sides of the target
                if pos + 1 <= self.max_pos:
                    orders.append({"side": "buy", "type": "limit", "price": round(bb, 2), "qty": 1})
                if pos - 1 >= -self.max_pos:
                    orders.append({"side": "sell", "type": "limit", "price": round(ba, 2), "qty": 1})

        return orders[: self.max_orders]
