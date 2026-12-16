# Strategy: Trend-following on a ~40/160-step EMA spread with hysteresis, a 50-step minimum and 300-step maximum hold and a volatility stop, scaling toward the target with passive quotes around it and small nudge trades so the position changes at least every third step.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Signal state
        self.a_fast = 2.0 / (40.0 + 1.0)
        self.a_slow = 2.0 / (160.0 + 1.0)
        self.fast = None
        self.slow = None
        self.var_d = None
        self.var_r = None
        self.last_mid = None
        self.n = 0
        self.warmup = 100

        # Position state machine
        self.state = 0
        self.entry_step = 0
        self.entry_price = 0.0
        self.block = 0
        self.min_hold = 50
        self.max_hold = 300

        # Activity tracking
        self.prev_pos = None
        self.idle = 0
        self.toggle = 1

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _finite(self, x):
        try:
            return x is not None and math.isfinite(float(x))
        except Exception:
            return False

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = obs.get("mid")
        if not self._finite(mid):
            return []
        mid = float(mid)
        step = int(obs.get("step", self.n))
        pos = int(obs.get("position", 0))

        # Track whether the position changed since the last step
        if self.prev_pos is not None and pos != self.prev_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.prev_pos = pos

        # Update EMAs and volatility estimates
        if self.fast is None:
            self.fast = mid
            self.slow = mid
            self.var_d = 0.0
            self.var_r = (self.tick * 2.0) ** 2
        else:
            r = mid - self.last_mid
            self.var_r += 0.02 * (r * r - self.var_r)
            self.fast += self.a_fast * (mid - self.fast)
            self.slow += self.a_slow * (mid - self.slow)
            d = self.fast - self.slow
            self.var_d += (1.0 / 500.0) * (d * d - self.var_d)
        self.last_mid = mid
        self.n += 1

        d = self.fast - self.slow
        sd = math.sqrt(max(self.var_d, 1e-12))
        sd = max(sd, self.tick * 0.5)
        z = d / sd
        sigma = math.sqrt(max(self.var_r, 1e-12))

        # Order-flow confirmation from recent signed trades
        vols = obs.get("trade_volumes") or []
        flow = 0.0
        if len(vols) > 0:
            v = np.asarray(vols[-30:], dtype=float)
            tot = float(np.sum(np.abs(v)))
            if tot > 0:
                flow = float(np.sum(v)) / tot

        # State machine
        if self.n > self.warmup:
            if self.state == 0:
                if abs(z) < 0.25:
                    self.block = 0
                if z > 1.0 and self.block != 1 and flow > -0.5:
                    self.state = 1
                    self.entry_step = step
                    self.entry_price = mid
                elif z < -1.0 and self.block != -1 and flow < 0.5:
                    self.state = -1
                    self.entry_step = step
                    self.entry_price = mid
            else:
                held = step - self.entry_step
                adverse = self.state * (self.entry_price - mid)
                stop = max(3.5 * sigma * math.sqrt(150.0), 10 * self.tick)
                stopped = adverse > stop
                timed_out = held >= self.max_hold
                faded = held >= self.min_hold and self.state * z < 0.2
                if stopped or timed_out or faded:
                    self.block = self.state if (stopped or timed_out) else 0
                    self.state = 0

        # Target position
        if self.state != 0:
            extra = max(0.0, abs(z) - 1.0)
            size = min(90, 50 + 10 * int(extra / 0.5))
            target = self.state * size
        else:
            target = 0
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        # Book prices
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._finite(bb) or float(bb) <= 0:
            bb = mid - self.tick
        if not self._finite(ba) or float(ba) <= 0:
            ba = mid + self.tick
        bb = float(bb)
        ba = float(ba)
        if ba <= bb:
            ba = bb + self.tick
        spread_ticks = int(round((ba - bb) / self.tick))
        if spread_ticks >= 2:
            buy_px = self._rp(bb + self.tick)
            sell_px = self._rp(ba - self.tick)
        else:
            buy_px = self._rp(bb)
            sell_px = self._rp(ba)
        if buy_px >= sell_px:
            buy_px = self._rp(bb)
            sell_px = self._rp(ba)

        orders = []
        room_buy = self.max_pos - pos
        room_sell = self.max_pos + pos

        # Market orders: urgency when far from target, nudge when idle
        mkt_dir = 0
        if abs(diff) >= 30:
            q = min(abs(diff) - 20, self.max_q)
            if diff > 0:
                q = min(q, room_buy)
                if q > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
                    mkt_dir = 1
            else:
                q = min(q, room_sell)
                if q > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                    mkt_dir = -1
        elif self.idle >= 2:
            if diff != 0:
                dirn = 1 if diff > 0 else -1
                q = min(abs(diff), 3)
            else:
                dirn = self.toggle
                self.toggle = -self.toggle
                q = 1
            if dirn > 0 and room_buy <= 0:
                dirn = -1
            if dirn < 0 and room_sell <= 0:
                dirn = 1
            if dirn > 0:
                q = min(q, room_buy)
                if q > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
                    mkt_dir = 1
            else:
                q = min(q, room_sell)
                if q > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                    mkt_dir = -1

        # Passive quotes skewed toward the target
        executed = 0
        if mkt_dir > 0:
            executed = int(orders[-1]["qty"])
        elif mkt_dir < 0:
            executed = -int(orders[-1]["qty"])
        eff_pos = pos + executed
        rem = target - eff_pos
        qb = int(max(0, min(self.max_q, rem + 3)))
        qs = int(max(0, min(self.max_q, -rem + 3)))
        qb = min(qb, max(0, self.max_pos - eff_pos))
        qs = min(qs, max(0, self.max_pos + eff_pos))

        if qb > 0 and mkt_dir >= 0 and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit", "price": buy_px, "qty": qb})
        if qs > 0 and mkt_dir <= 0 and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit", "price": sell_px, "qty": qs})

        return orders[: self.max_orders]
