# Strategy: Slow-horizon contrarian mean-reverter that sets its position against the z-scored deviation of mid price from a long EWMA anchor, using passive touch orders and stepping in with market orders when the gap is large or it has been idle.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        # Slow anchor (~120-step half-life) and deviation variance estimator
        self.alpha = 1.0 - math.exp(math.log(0.5) / 120.0)
        self.var_alpha = 1.0 - math.exp(math.log(0.5) / 200.0)
        self.ema = None
        self.dev_var = None
        self.ref_ema = None  # proxy for exchange reference price (~300 steps)
        self.ref_alpha = 2.0 / 301.0
        self.last_pos = 0
        self.idle = 0
        self.last_mid = None

    def _clip_price(self, p, ref):
        if ref is not None and ref > 0:
            lo = ref * 0.951
            hi = ref * 1.049
            p = min(max(p, lo), hi)
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        pos = int(obs.get("position", 0))
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")
        tp = obs.get("trade_prices") or []

        valid = lambda x: x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0
        if not valid(mid):
            if valid(bb) and valid(ba):
                mid = 0.5 * (bb + ba)
            elif tp:
                mid = float(tp[-1])
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        mid = float(mid)
        self.last_mid = mid
        if not valid(bb):
            bb = mid - self.tick
        if not valid(ba):
            ba = mid + self.tick

        # Idle tracking
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # Update slow anchor and reference proxy
        last_trade = float(tp[-1]) if tp else mid
        if self.ema is None:
            self.ema = mid
            self.dev_var = (mid * 0.002) ** 2
            self.ref_ema = last_trade
        else:
            self.ema += self.alpha * (mid - self.ema)
            self.ref_ema += self.ref_alpha * (last_trade - self.ref_ema)
        dev = mid - self.ema
        self.dev_var += self.var_alpha * (dev * dev - self.dev_var)
        sd = math.sqrt(max(self.dev_var, (self.tick * 0.5) ** 2))
        z = dev / sd

        # Contrarian target: lean against stretched moves, saturate at |z|=2.5
        frac = -math.tanh(z / 1.6)
        target = int(round(frac * self.max_pos))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        orders = []
        ref = self.ref_ema

        if diff == 0:
            if self.idle >= 2:
                # Nudge further in the contrarian direction, or trim if at limit
                d = -1 if z > 0 else 1
                if abs(pos + 2 * d) > self.max_pos:
                    d = -d
                side = "buy" if d > 0 else "sell"
                orders.append({"side": side, "type": "market", "qty": 2})
            return orders

        side = "buy" if diff > 0 else "sell"
        qty = min(abs(diff), self.max_qty)
        urgent = abs(diff) >= 25 or self.idle >= 2

        if urgent:
            orders.append({"side": side, "type": "market", "qty": qty})
            rem = min(abs(diff) - qty, self.max_qty)
            if rem > 0:
                px = bb if side == "buy" else ba
                orders.append({"side": side, "type": "limit",
                               "price": self._clip_price(px, ref), "qty": rem})
        else:
            # Passive at touch, with a slice one tick inside when spread allows
            spread = ba - bb
            if spread > 1.5 * self.tick and qty >= 2:
                q1 = qty // 2
                q2 = qty - q1
                if side == "buy":
                    p_in = bb + self.tick
                    p_t = bb
                else:
                    p_in = ba - self.tick
                    p_t = ba
                orders.append({"side": side, "type": "limit",
                               "price": self._clip_price(p_in, ref), "qty": q1})
                orders.append({"side": side, "type": "limit",
                               "price": self._clip_price(p_t, ref), "qty": q2})
            else:
                px = bb if side == "buy" else ba
                orders.append({"side": side, "type": "limit",
                               "price": self._clip_price(px, ref), "qty": qty})

        return orders[: self.max_orders]
