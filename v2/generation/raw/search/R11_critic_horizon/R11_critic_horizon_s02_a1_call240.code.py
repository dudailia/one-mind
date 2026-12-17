# Strategy: Slow contrarian mean-reversion that fades the smoothed price's deviation from a ~300-step EMA, holding positions about 50-300 steps with a minimum hold, a time-decay exit and a trend-breakout cutoff, while quoting small passive orders at the touch to stay active.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.a_slow = 2.0 / 301.0
        self.a_fast = 2.0 / 21.0
        self.a_var = 1.0 / 250.0

        self.ema_slow = None
        self.ema_fast = None
        self.var = None
        self.n = 0

        self.pos_sign = 0
        self.sign_start = 0
        self.min_hold = 50
        self.max_hold = 300
        self.decay_len = 100

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        mid = obs.get("mid", None)
        bb = obs.get("best_bid", None)
        ba = obs.get("best_ask", None)
        pos = int(obs.get("position", 0))

        if mid is None or not np.isfinite(mid) or mid <= 0:
            tp = obs.get("trade_prices", []) or []
            if len(tp) == 0:
                return []
            mid = float(tp[-1])
        mid = float(mid)
        if bb is None or not np.isfinite(bb) or bb <= 0:
            bb = mid - self.tick
        if ba is None or not np.isfinite(ba) or ba <= 0:
            ba = mid + self.tick
        bb = float(bb)
        ba = float(ba)
        if ba <= bb:
            ba = bb + self.tick
        spread = ba - bb

        # ---- state update ----
        if self.ema_slow is None:
            tp = obs.get("trade_prices", []) or []
            base = float(np.mean(tp)) if len(tp) > 0 else mid
            self.ema_slow = 0.5 * base + 0.5 * mid
            self.ema_fast = mid
            self.var = max((4 * spread) ** 2, (mid * 0.002) ** 2)
        self.n += 1
        self.ema_fast += self.a_fast * (mid - self.ema_fast)
        self.ema_slow += self.a_slow * (mid - self.ema_slow)
        dev = self.ema_fast - self.ema_slow
        self.var += self.a_var * (dev * dev - self.var)
        floor_sd = max(2 * spread, mid * 0.0005, self.tick)
        sd = max(math.sqrt(max(self.var, 0.0)), floor_sd)
        z = dev / sd

        # track holding age by sign of position
        s = 1 if pos > 0 else (-1 if pos < 0 else 0)
        if s != self.pos_sign:
            self.pos_sign = s
            self.sign_start = step
        age = step - self.sign_start

        # ---- target position (contrarian on slow deviation) ----
        warm = min(1.0, self.n / 80.0)
        az = abs(z)
        strength = math.tanh(az / 1.6)
        # trend breakout: fading a runaway move is dangerous, cut exposure
        if az > 3.0:
            strength *= max(0.0, 1.0 - (az - 3.0) / 1.5)
        target = -np.sign(z) * strength * 0.9 * self.max_pos * warm

        # minimum hold: don't flip or flatten the current position too early
        if s != 0 and age < self.min_hold and az < 3.5:
            if np.sign(target) != s:
                target = s * max(3.0, 0.5 * abs(pos))
        # time-based exit: decay exposure after max_hold steps in the same sign
        if s != 0 and age > self.max_hold:
            cap = self.max_pos * max(0.0, 1.0 - (age - self.max_hold) / float(self.decay_len))
            if np.sign(target) == s:
                target = s * min(abs(target), cap)

        target = int(round(max(-self.max_pos, min(self.max_pos, target))))
        diff = target - pos

        orders = []

        # quote prices: join touch, or improve by one tick if spread is wide
        if spread > 2.5 * self.tick:
            bid_px = self._round(bb + self.tick)
            ask_px = self._round(ba - self.tick)
        else:
            bid_px = self._round(bb)
            ask_px = self._round(ba)
        if ask_px <= bid_px:
            bid_px = self._round(bb)
            ask_px = self._round(ba)

        # ---- rebalance toward target ----
        if abs(diff) >= 8:
            q = int(min(self.max_qty, max(2, abs(diff) // 2)))
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": q})
            rem = min(self.max_qty, abs(diff) - q)
            if rem > 0:
                if diff > 0:
                    orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": int(rem)})
                else:
                    orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": int(rem)})
        elif abs(diff) >= 1:
            q = int(min(self.max_qty, abs(diff)))
            if diff > 0:
                orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": q})
            else:
                orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": q})

        # ---- small two-sided passive quotes, skewed toward target ----
        base_q = 2
        skew = 1 if diff > 2 else (-1 if diff < -2 else 0)
        qb = base_q + (1 if skew > 0 else 0) - (1 if skew < 0 else 0)
        qa = base_q + (1 if skew < 0 else 0) - (1 if skew > 0 else 0)
        if pos + qb > self.max_pos:
            qb = max(0, self.max_pos - pos)
        if pos - qa < -self.max_pos:
            qa = max(0, self.max_pos + pos)
        if qb > 0:
            orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": int(qb)})
        if qa > 0:
            orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": int(qa)})

        # keep the book from going idle: if nothing would change, nudge with a tiny market order
        if abs(diff) == 0 and step % 9 == 0 and abs(pos) < self.max_pos:
            side = "sell" if z > 0 else "buy"
            orders.append({"side": side, "type": "market", "qty": 1})

        return orders[: self.max_orders]
