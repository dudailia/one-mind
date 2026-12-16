# Strategy: Slow EMA-trend plus order-flow target-position strategy that builds and holds directional positions for roughly 50-300 steps (with min-hold, max-age and volatility stops), executing toward the target with passive quotes and small market orders so the position changes at least every couple of steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.ema_f = None
        self.ema_s = None
        self.var = None
        self.last_mid = None
        self.last_pos = 0
        self.last_change = 0
        self.entry_step = 0
        self.entry_price = None
        self.cooldown_until = -1
        self.cooldown_side = 0
        self.jit = 1
        self.a_f = 2.0 / (40 + 1)
        self.a_s = 2.0 / (200 + 1)
        self.a_v = 0.02
        self._orders = []
        self._planned = 0

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _sgn(self, x):
        return 1 if x > 0 else (-1 if x < 0 else 0)

    def _clip_qty(self, side, qty, pos_after):
        if side == "buy":
            room = self.max_pos - pos_after
        else:
            room = self.max_pos + pos_after
        return int(max(0, min(qty, room, self.max_q)))

    def _add_market(self, side, qty):
        q = self._clip_qty(side, qty, self._planned)
        if q > 0 and len(self._orders) < self.max_orders:
            self._orders.append({"side": side, "type": "market", "qty": q})
            if side == "buy":
                self._planned += q
            else:
                self._planned -= q

    def _add_limit(self, side, qty, price):
        q = self._clip_qty(side, qty, self._planned)
        if q > 0 and len(self._orders) < self.max_orders and price > 0:
            self._orders.append({"side": side, "type": "limit",
                                 "price": self._rp(price), "qty": q})

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        mid = obs.get("mid", None)
        bb = obs.get("best_bid", None)
        ba = obs.get("best_ask", None)
        tp = obs.get("trade_prices", []) or []
        tv = obs.get("trade_volumes", []) or []

        if mid is None or not np.isfinite(mid) or mid <= 0:
            if len(tp) > 0 and np.isfinite(tp[-1]) and tp[-1] > 0:
                mid = float(tp[-1])
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        mid = float(mid)
        bb_ok = bb is not None and np.isfinite(bb) and bb > 0
        ba_ok = ba is not None and np.isfinite(ba) and ba > 0

        # --- indicators ---
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
            self.var = (mid * 0.0005) ** 2
        else:
            d = mid - self.last_mid
            self.var = (1 - self.a_v) * self.var + self.a_v * d * d
            self.ema_f += self.a_f * (mid - self.ema_f)
            self.ema_s += self.a_s * (mid - self.ema_s)
        self.last_mid = mid
        sigma = max(math.sqrt(max(self.var, 0.0)), 0.5 * self.tick)

        flow = 0.0
        if len(tv) > 0:
            v = np.asarray(tv[-30:], dtype=float)
            v = v[np.isfinite(v)]
            if v.size > 0:
                flow = float(np.sum(v) / (np.sum(np.abs(v)) + 1.0))

        z = (self.ema_f - self.ema_s) / (sigma * 10.0) + 0.3 * flow
        raw = self.max_pos * math.tanh(z / 1.5)
        target = int(round(raw / 5.0)) * 5
        target = max(-self.max_pos, min(self.max_pos, target))

        # --- position bookkeeping ---
        if pos != self.last_pos:
            self.last_change = step
            if pos == 0:
                self.entry_price = None
            elif self._sgn(pos) != self._sgn(self.last_pos):
                self.entry_step = step
                self.entry_price = mid
        self.last_pos = pos
        if pos != 0 and self.entry_price is None:
            self.entry_step = step
            self.entry_price = mid

        # --- exits: stop loss and max holding age ---
        stopped = False
        if pos != 0:
            age = step - self.entry_step
            adverse = (self.entry_price - mid) * self._sgn(pos)
            if adverse > 40.0 * sigma or age > 300:
                stopped = True
                self.cooldown_until = step + 30
                self.cooldown_side = self._sgn(pos)

        if step < self.cooldown_until and self.cooldown_side != 0:
            if self._sgn(target) == self.cooldown_side:
                target = 0
        if stopped:
            target = 0

        # --- minimum hold: do not abandon a fresh position before ~50 steps ---
        if pos != 0 and not stopped:
            age = step - self.entry_step
            s = self._sgn(pos)
            if age < 50 and target * s < 10:
                target = s * min(10, abs(pos))

        diff = target - pos
        idle = step - self.last_change
        self._orders = []
        self._planned = pos

        spread_ticks = (ba - bb) / self.tick if (bb_ok and ba_ok) else 0
        improve = self.tick if spread_ticks >= 3 else 0.0

        if diff != 0:
            side = "buy" if diff > 0 else "sell"
            ad = abs(diff)
            urgent = stopped or ad >= 15
            if urgent:
                n = min(4, ad)
                self._add_market(side, n)
                rem = ad - n
            elif idle >= 1:
                n = min(2, ad)
                self._add_market(side, n)
                rem = ad - n
            else:
                rem = ad
            if rem > 0:
                if side == "buy" and bb_ok:
                    self._add_limit("buy", min(self.max_q, rem), bb + improve)
                elif side == "sell" and ba_ok:
                    self._add_limit("sell", min(self.max_q, rem), ba - improve)
        else:
            # at target: small oscillation around target to keep trading active
            if idle >= 1:
                side = "buy" if self.jit > 0 else "sell"
                if (side == "buy" and pos >= self.max_pos) or (side == "sell" and pos <= -self.max_pos):
                    side = "sell" if side == "buy" else "buy"
                self._add_market(side, 1)
                self.jit = -self.jit
            else:
                if bb_ok:
                    self._add_limit("buy", 1, bb)
                if ba_ok:
                    self._add_limit("sell", 1, ba)

        return list(self._orders)
