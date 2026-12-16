# Strategy: Adaptive-normalized EMA-crossover trend follower that holds directional positions for roughly 50-300 steps, with hysteresis entries and exits, a time stop and a volatility stop, executed by passive touch quotes, market orders and a small inventory dither so the position changes frequently.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # signal state
        self.a_fast = 2.0 / (60 + 1)
        self.a_slow = 2.0 / (240 + 1)
        self.a_vol = 1.0 / 100.0
        self.a_norm = 1.0 / 500.0
        self.a_flow = 0.05
        self.ema_f = None
        self.ema_s = None
        self.vol = None
        self.raw_var = None
        self.flow_ema = 0.0
        self.last_mid = None

        # trade state machine
        self.direction = 0
        self.entry_step = 0
        self.entry_price = 0.0
        self.cooldown_until = 0
        self.warmup = 60
        self.min_hold = 50
        self.max_hold = 300
        self.enter_th = 0.8
        self.exit_th = 0.15
        self.flip_th = 0.8

        # activity state
        self.last_pos = 0
        self.last_change_step = 0
        self.dither = 1
        self.dither_size = 3

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        mid = obs.get("mid", None)
        if mid is None or not math.isfinite(mid) or mid <= 0:
            mid = self.last_mid
            if mid is None:
                return []
        mid = float(mid)

        # ---------- signal updates ----------
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
            self.vol = max(mid * 1e-4, self.tick)
            self.last_mid = mid
        else:
            d = abs(mid - self.last_mid)
            self.vol = (1 - self.a_vol) * self.vol + self.a_vol * max(d, 0.25 * self.tick)
            self.ema_f += self.a_fast * (mid - self.ema_f)
            self.ema_s += self.a_slow * (mid - self.ema_s)
            self.last_mid = mid

        raw = (self.ema_f - self.ema_s) / (self.vol * math.sqrt(60.0) + 1e-12)

        vols = obs.get("trade_volumes", []) or []
        recent = vols[-20:]
        tot = sum(abs(v) for v in recent)
        imb = (sum(recent) / tot) if tot > 0 else 0.0
        self.flow_ema += self.a_flow * (imb - self.flow_ema)
        raw += 0.3 * self.flow_ema

        if self.raw_var is None:
            self.raw_var = max(raw * raw, 1.0)
        else:
            self.raw_var = (1 - self.a_norm) * self.raw_var + self.a_norm * raw * raw
        z = raw / math.sqrt(self.raw_var + 1e-12)

        # ---------- position bookkeeping ----------
        pos = int(obs.get("position", 0))
        if pos != self.last_pos:
            self.last_change_step = step
            self.last_pos = pos

        # ---------- state machine (entries / exits) ----------
        if self.direction != 0:
            held = step - self.entry_step
            upnl = self.direction * (mid - self.entry_price)
            stop = 3.0 * self.vol * math.sqrt(200.0)
            if held >= self.min_hold and z * self.direction < -self.flip_th:
                # reversal: flip directly
                self.direction = -self.direction
                self.entry_step = step
                self.entry_price = mid
            elif (held >= self.min_hold and z * self.direction < self.exit_th) \
                    or held >= self.max_hold \
                    or (held >= 10 and upnl < -stop):
                self.direction = 0
                self.cooldown_until = step + 20

        if self.direction == 0 and step >= self.warmup and step >= self.cooldown_until:
            if abs(z) > self.enter_th:
                self.direction = 1 if z > 0 else -1
                self.entry_step = step
                self.entry_price = mid

        # ---------- target position ----------
        if self.direction != 0:
            strength = min(1.0, max(0.0, (abs(z) - self.exit_th) / 1.5))
            size = 30.0 + 60.0 * strength
            held = step - self.entry_step
            remaining = self.max_hold - held
            if remaining < 50:
                size *= max(0.0, remaining / 50.0)
            target = int(round(self.direction * size))
        else:
            target = 0

        if step % 15 == 0:
            self.dither = -self.dither
        target_eff = target + self.dither * self.dither_size
        target_eff = max(-self.max_pos, min(self.max_pos, target_eff))
        diff = target_eff - pos

        # ---------- book prices ----------
        bb = obs.get("best_bid", None)
        ba = obs.get("best_ask", None)
        if bb is None or not math.isfinite(bb) or bb <= 0:
            bb = mid - self.tick
        if ba is None or not math.isfinite(ba) or ba <= 0:
            ba = mid + self.tick
        if ba <= bb:
            bb, ba = mid - self.tick, mid + self.tick
        spread = ba - bb

        orders = []
        used_market = False

        # ---------- execution ----------
        if abs(diff) >= 12:
            q = min(abs(diff), 6, self.max_qty)
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)})
            used_market = True
        elif diff != 0:
            q = min(abs(diff), self.max_qty)
            if diff > 0:
                px = bb + self.tick if spread > 1.5 * self.tick else bb
                orders.append({"side": "buy", "type": "limit", "price": self._rp(px), "qty": int(q)})
            else:
                px = ba - self.tick if spread > 1.5 * self.tick else ba
                orders.append({"side": "sell", "type": "limit", "price": self._rp(px), "qty": int(q)})

        # small opposite-side passive quote when near target (captures spread, adds activity)
        if abs(diff) < 5:
            if diff >= 0 and pos - 2 >= -self.max_pos:
                orders.append({"side": "sell", "type": "limit", "price": self._rp(ba), "qty": 2})
            elif diff < 0 and pos + 2 <= self.max_pos:
                orders.append({"side": "buy", "type": "limit", "price": self._rp(bb), "qty": 2})

        # activity enforcer: never let the position sit unchanged for long
        if not used_market and step - self.last_change_step >= 2:
            if diff != 0:
                side = "buy" if diff > 0 else "sell"
            else:
                self.dither = -self.dither
                side = "buy" if self.dither > 0 else "sell"
            if side == "buy" and pos + 2 > self.max_pos:
                side = "sell"
            elif side == "sell" and pos - 2 < -self.max_pos:
                side = "buy"
            orders.append({"side": side, "type": "market", "qty": 2})

        return orders[: self.max_orders]
