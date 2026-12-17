# Strategy: Reads liquidity conditions (spread vs its own slow norm and total top-5 resting depth vs its slow norm) and fades sharp 3-step mid-price jumps that happen while the book is thin, treating them as temporary impact, but mildly follows jumps that happen in thick liquidity, holding a decaying position for roughly 5-20 steps.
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
        self.ema_spread = None
        self.ema_depth = None
        self.alpha_slow = 1.0 / 150.0
        self.s = 0.0
        self.decay = 0.9
        self.gain = 0.35
        self.warmup = 15

    def _orders_for(self, diff, obs):
        orders = []
        if diff == 0:
            return orders
        side = "buy" if diff > 0 else "sell"
        n = abs(diff)
        if n >= 2:
            while n > 0 and len(orders) < self.max_orders:
                q = min(n, self.max_qty)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                n -= q
        else:
            bb = obs.get("best_bid")
            ba = obs.get("best_ask")
            if side == "buy" and bb is not None and bb > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(float(bb), 2), "qty": 1})
            elif side == "sell" and ba is not None and ba > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(float(ba), 2), "qty": 1})
            else:
                orders.append({"side": side, "type": "market", "qty": 1})
        return orders

    def on_tick(self, obs: dict) -> list:
        try:
            mid = float(obs.get("mid", 0.0) or 0.0)
            if not (mid > 0 and math.isfinite(mid)):
                return []
            self.mids.append(mid)
            if len(self.mids) > self.hist_len:
                self.mids.pop(0)

            spread = float(obs.get("spread", 0.0) or 0.0)
            if not math.isfinite(spread) or spread <= 0:
                spread = self.tick
            bids = obs.get("bids", []) or []
            asks = obs.get("asks", []) or []
            depth = 0.0
            for lvl in bids[:5]:
                depth += abs(float(lvl[1]))
            for lvl in asks[:5]:
                depth += abs(float(lvl[1]))
            depth = max(depth, 1.0)

            if self.ema_spread is None:
                self.ema_spread = spread
                self.ema_depth = depth
            else:
                a = self.alpha_slow
                self.ema_spread += a * (spread - self.ema_spread)
                self.ema_depth += a * (depth - self.ema_depth)

            position = int(obs.get("position", 0) or 0)

            if len(self.mids) < self.warmup:
                self.s *= self.decay
                return []

            m = np.asarray(self.mids, dtype=float)
            d1 = np.diff(m[-101:])
            vol = float(np.std(d1)) if d1.size > 2 else self.tick
            vol = max(vol, 0.5 * self.tick)

            d3 = m[-1] - m[-4]
            jz = d3 / (vol * math.sqrt(3.0))
            jz = max(-4.0, min(4.0, jz))

            spr_ratio = spread / max(self.ema_spread, 1e-9)
            depth_ratio = depth / max(self.ema_depth, 1e-9)
            thin = 0.5 * (spr_ratio - 1.0) + 0.5 * (1.0 - depth_ratio)
            thin = max(-1.0, min(2.0, thin))
            # thin book -> fade jump (temporary impact); thick book -> mild follow
            g = thin + 0.15 if thin > -0.05 else 0.6 * thin
            g = max(-0.6, min(2.0, g))
            impulse = -jz * g

            self.s = self.s * self.decay + self.gain * impulse
            self.s = max(-6.0, min(6.0, self.s))

            target = int(round(self.max_pos * math.tanh(self.s / 1.5)))
            target = max(-self.max_pos, min(self.max_pos, target))
            diff = target - position
            return self._orders_for(diff, obs)
        except Exception:
            return []
