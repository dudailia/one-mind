# Strategy: Slow-regime trend allocator that sets a core position from a long-horizon (150/400-step) volatility-normalized EMA spread refreshed only every 10 steps, and overlays a fixed-schedule triangular inventory cycle executed with small market orders, so its trading ignores order-book imbalance, short-term trade flow and short-horizon price moves.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.ema_a = None
        self.ema_b = None
        self.alpha_a = 2.0 / (150 + 1)
        self.alpha_b = 2.0 / (400 + 1)
        self.var = None
        self.alpha_var = 0.01
        self.spread_ema = None

        self.core = 0
        self.core_cap = int(0.55 * self.max_pos)
        self.rebalance_every = 10
        self.warmup = 100

        self.period = 30
        self.amp = 0.25 * self.max_pos
        self.phase0 = int(np.random.randint(0, self.period))
        self.lim = int(0.95 * self.max_pos)

        self.last_pos = 0
        self.idle = 0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _cycle(self, step):
        ph = ((step + self.phase0) % self.period) / float(self.period)
        tri = 4.0 * abs(ph - 0.5) - 1.0
        return self.amp * tri

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)
        have_bb = bb is not None and np.isfinite(bb) and bb > 0
        have_ba = ba is not None and np.isfinite(ba) and ba > 0

        prev = self.mids[-1] if self.mids else mid
        self.mids.append(mid)
        if len(self.mids) > 600:
            self.mids = self.mids[-600:]

        d = mid - prev
        if self.var is None:
            self.var = (2 * self.tick) ** 2
        else:
            self.var += self.alpha_var * (d * d - self.var)
        sigma = math.sqrt(max(self.var, 1e-12)) + 1e-9

        if self.ema_a is None:
            self.ema_a = mid
            self.ema_b = mid
        else:
            self.ema_a += self.alpha_a * (mid - self.ema_a)
            self.ema_b += self.alpha_b * (mid - self.ema_b)

        spread = float(ba - bb) if (have_bb and have_ba) else 2 * self.tick
        if self.spread_ema is None:
            self.spread_ema = spread
        else:
            self.spread_ema += 0.02 * (spread - self.spread_ema)

        # Core position: slow trend, refreshed on a coarse schedule
        n = len(self.mids)
        if n >= self.warmup and step % self.rebalance_every == 0:
            z = (self.ema_a - self.ema_b) / (sigma * math.sqrt(150.0))
            self.core = int(round(self.core_cap * math.tanh(1.5 * z)))
        elif n < self.warmup:
            self.core = 0

        target = self.core + self._cycle(step)
        target = int(round(max(-self.lim, min(self.lim, target))))
        diff = target - pos

        if diff == 0 and self.idle >= 2:
            nxt = self._cycle(step + 1) - self._cycle(step)
            diff = 1 if nxt >= 0 else -1

        if diff == 0:
            return []

        ref = float(np.mean(self.mids[-300:]))
        upper = ref * 1.045
        lower = ref * 0.955
        wide = spread > 4.0 * max(self.spread_ema, self.tick)

        orders = []
        q = min(abs(diff), self.max_qty)
        if diff > 0:
            q = min(q, self.max_pos - pos)
            if q <= 0:
                return []
            if have_ba and not wide and ba <= upper:
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
            else:
                px = min(mid, upper)
                px = round(math.floor(px / self.tick + 1e-9) * self.tick, 2)
                orders.append({"side": "buy", "type": "limit", "price": px, "qty": int(q)})
        else:
            q = min(q, self.max_pos + pos)
            if q <= 0:
                return []
            if have_bb and not wide and bb >= lower:
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
            else:
                px = max(mid, lower)
                px = round(math.ceil(px / self.tick - 1e-9) * self.tick, 2)
                orders.append({"side": "sell", "type": "limit", "price": px, "qty": int(q)})

        return orders[: self.max_orders]
