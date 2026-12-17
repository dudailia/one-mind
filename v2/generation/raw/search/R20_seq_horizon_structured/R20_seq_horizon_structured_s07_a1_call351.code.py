# Strategy: Fades sharp 1-3 step mid-price jumps (mid minus a ~3-step EMA, volatility-normalized) and amplifies the bet when the bid-ask spread is wide relative to its norm (liquidity-shock overshoot), holding contrarian positions for about 1-10 steps and unwinding as the jump reverts or decays.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_mid = None
        self.ema_fast = None
        self.vol = None
        self.spr_avg = None
        self.alpha_fast = 0.35   # ~3-step memory for the jump reference
        self.alpha_vol = 0.06
        self.alpha_spr = 0.02

    def _valid(self, x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    def on_tick(self, obs: dict) -> list:
        try:
            mid = obs.get("mid")
            bb = obs.get("best_bid")
            ba = obs.get("best_ask")
            pos = int(obs.get("position", 0))
            if not self._valid(mid):
                return []
            mid = float(mid)
            spread = obs.get("spread")
            if not (self._valid(bb) and self._valid(ba)):
                bb = mid - self.tick
                ba = mid + self.tick
            if spread is None or not math.isfinite(spread) or spread <= 0:
                spread = max(ba - bb, self.tick)
            spread = max(float(spread), self.tick)

            if self.prev_mid is None:
                self.prev_mid = mid
                self.ema_fast = mid
                self.vol = self.tick
                self.spr_avg = spread
                return []

            d = mid - self.prev_mid
            self.prev_mid = mid
            self.vol = (1 - self.alpha_vol) * self.vol + self.alpha_vol * abs(d)
            vol = max(self.vol, 0.5 * self.tick)

            # deviation of mid from its very short reference (before updating it)
            dev = mid - self.ema_fast
            self.ema_fast = (1 - self.alpha_fast) * self.ema_fast + self.alpha_fast * mid

            spr_ratio = spread / max(self.spr_avg, self.tick)
            self.spr_avg = (1 - self.alpha_spr) * self.spr_avg + self.alpha_spr * spread

            # liquidity-shock amplifier: wide spread => overshoot more likely to revert
            shock = min(max(spr_ratio, 0.5), 3.0)
            z = -(dev / vol) * math.sqrt(shock)

            if abs(z) < 0.3:
                target = 0
            else:
                target = int(round(math.tanh(0.55 * z) * self.max_pos))
            target = max(-self.max_pos, min(self.max_pos, target))

            diff = target - pos
            if abs(diff) < 2:
                return []

            orders = []
            side = "buy" if diff > 0 else "sell"
            remaining = abs(diff)
            urgent = remaining >= 10 or target == 0 and abs(pos) > 0
            wide = (ba - bb) > 2.5 * self.tick

            if side == "buy":
                price = ba if (urgent or not wide) else bb + self.tick
            else:
                price = bb if (urgent or not wide) else ba - self.tick
            price = round(round(price / self.tick) * self.tick, 2)

            n = 0
            while remaining > 0 and n < min(4, self.max_orders):
                q = min(remaining, self.max_qty)
                orders.append({"side": side, "type": "limit", "price": price, "qty": int(q)})
                remaining -= q
                n += 1
            return orders
        except Exception:
            return []
