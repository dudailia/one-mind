# Strategy: Trend-following on a ~100-step EMA-crossover signal that holds a hysteresis-filtered base position for roughly 50-300 steps, steps in and out gradually, and adds a small inventory dither so the position changes at least every few steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Signal state
        self.ema_fast = None
        self.ema_slow = None
        self.a_fast = 2.0 / (40 + 1)
        self.a_slow = 2.0 / (160 + 1)
        self.vol2 = None
        self.a_vol = 0.02
        self.last_mid = None

        # Base position management
        self.base_pos = 0
        self.hold_age = 0
        self.min_hold = 50
        self.max_hold = 300
        self.cooldown = 0
        self.entry_price = None

        # Activity tracking
        self.last_pos = 0
        self.idle = 0
        self.warmup = 40
        self.dither_amp = 3

    # ---------- helpers ----------
    def _book(self, obs):
        mid = obs.get("mid")
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if bb is None or (isinstance(bb, float) and math.isnan(bb)):
            bb = bids[0][0] if bids else None
        if ba is None or (isinstance(ba, float) and math.isnan(ba)):
            ba = asks[0][0] if asks else None
        if mid is None or (isinstance(mid, float) and math.isnan(mid)):
            if bb is not None and ba is not None:
                mid = 0.5 * (bb + ba)
            elif obs.get("trade_prices"):
                mid = obs["trade_prices"][-1]
            else:
                mid = bb if bb is not None else ba
        if mid is None:
            return None, None, None
        if bb is None:
            bb = mid - self.tick
        if ba is None:
            ba = mid + self.tick
        return float(mid), float(bb), float(ba)

    def _rnd(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _flow(self, obs):
        vols = obs.get("trade_volumes") or []
        if not vols:
            return 0.0
        v = np.asarray(vols[-50:], dtype=float)
        tot = float(np.sum(np.abs(v)))
        if tot <= 0:
            return 0.0
        return float(np.sum(v)) / tot

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._step_logic(obs)
        except Exception:
            return []

    def _step_logic(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        mid, bb, ba = self._book(obs)
        if mid is None:
            return []

        # activity bookkeeping
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # update EMAs and volatility
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
            self.vol2 = (0.5 * max(ba - bb, self.tick)) ** 2
        else:
            d = mid - self.last_mid
            self.vol2 = (1 - self.a_vol) * self.vol2 + self.a_vol * d * d
            self.ema_fast += self.a_fast * (mid - self.ema_fast)
            self.ema_slow += self.a_slow * (mid - self.ema_slow)
        self.last_mid = mid
        sigma = math.sqrt(max(self.vol2, 1e-12))
        scale = sigma * math.sqrt(100.0) + 1e-9

        # base target decision (slow timescale)
        self.hold_age += 1
        if self.cooldown > 0:
            self.cooldown -= 1

        if step >= self.warmup:
            trend = (self.ema_fast - self.ema_slow) / scale
            level = (mid - self.ema_slow) / scale
            flow = self._flow(obs)
            s = 0.9 * trend + 0.3 * level + 0.25 * flow
            raw = self.max_pos * math.tanh(0.9 * s)
            raw = int(round(raw / 10.0)) * 10
            lim = self.max_pos - self.dither_amp - 1
            raw = max(-lim, min(lim, raw))

            # stop-loss on the base position
            stopped = False
            if self.base_pos != 0 and self.entry_price is not None:
                if self.base_pos > 0:
                    adverse = self.entry_price - mid
                else:
                    adverse = mid - self.entry_price
                if adverse > 2.5 * scale:
                    self.base_pos = 0
                    self.hold_age = 0
                    self.cooldown = 30
                    self.entry_price = None
                    stopped = True

            # maximum holding period
            if not stopped and self.base_pos != 0 and self.hold_age > self.max_hold:
                self.base_pos = 0
                self.hold_age = 0
                self.cooldown = 30
                self.entry_price = None
                stopped = True

            if not stopped and self.cooldown == 0:
                flip = (self.base_pos != 0 and raw != 0 and (raw > 0) != (self.base_pos > 0))
                big = abs(raw - self.base_pos) >= 30
                if (flip or big) and (self.hold_age >= self.min_hold or self.base_pos == 0):
                    if raw != self.base_pos:
                        if raw != 0 and (self.base_pos == 0 or flip):
                            self.entry_price = mid
                        elif raw == 0:
                            self.entry_price = None
                        self.base_pos = raw
                        self.hold_age = 0

        # small dither around base keeps the book active
        phase = (step // 4) % 2
        dither = self.dither_amp if phase == 0 else -self.dither_amp
        target = self.base_pos + dither
        target = max(-self.max_pos, min(self.max_pos, target))

        delta = target - pos
        force = self.idle >= 2
        if delta == 0 and force:
            if pos < self.max_pos and (step % 2 == 0 or pos <= -self.max_pos):
                delta = 1
            else:
                delta = -1

        if delta == 0:
            return []

        side = "buy" if delta > 0 else "sell"
        qty_total = abs(delta)
        orders = []
        spread = ba - bb
        aggressive = force or qty_total >= 15

        if aggressive:
            # cross the spread; move at most 20 shares per step to scale in gradually
            qty_total = min(qty_total, 20)
            px = self._rnd(ba) if side == "buy" else self._rnd(bb)
            while qty_total > 0 and len(orders) < self.max_orders:
                q = min(qty_total, self.max_qty)
                orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
                qty_total -= q
        else:
            # passive join / improve by one tick when spread allows
            if side == "buy":
                px = bb + self.tick if spread > 2 * self.tick else bb
            else:
                px = ba - self.tick if spread > 2 * self.tick else ba
            q = min(qty_total, self.max_qty)
            orders.append({"side": side, "type": "limit", "price": self._rnd(px), "qty": int(q)})

        return orders
