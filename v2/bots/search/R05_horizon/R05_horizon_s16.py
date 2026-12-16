# Strategy: Slow EMA-crossover trend signal blended with smoothed book imbalance sets a target position held for roughly 300-1500 steps, which is approached and maintained in small 1-5 share increments using mostly passive quotes plus small market orders to keep trading continuous.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # slow signal state (timescale of hundreds of steps)
        self.a_fast = 2.0 / (200.0 + 1.0)
        self.a_slow = 2.0 / (800.0 + 1.0)
        self.a_vol = 1.0 / 400.0
        self.a_imb = 1.0 / 300.0
        self.ema_fast = None
        self.ema_slow = None
        self.vol = None
        self.imb = 0.0
        self.last_mid = None

        self.warmup = 200
        self.target = 0
        self.cap = int(0.9 * self.max_pos)

        # holding-period bookkeeping
        self.hold_sign = 0
        self.hold_start = 0
        self.min_hold = 300
        self.max_hold = 1500

        # activity bookkeeping
        self.last_pos = 0
        self.last_change_step = 0
        self.flip = 1

    def _update_signal(self, obs):
        mid = float(obs["mid"])
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
            self.vol = max(mid * 1e-4, self.tick)
            self.last_mid = mid
        else:
            d = abs(mid - self.last_mid)
            self.vol += self.a_vol * (d - self.vol)
            self.ema_fast += self.a_fast * (mid - self.ema_fast)
            self.ema_slow += self.a_slow * (mid - self.ema_slow)
            self.last_mid = mid

        bq = 0.0
        aq = 0.0
        for lvl in obs.get("bids", []) or []:
            bq += float(lvl[1])
        for lvl in obs.get("asks", []) or []:
            aq += float(lvl[1])
        tot = bq + aq
        inst = (bq - aq) / tot if tot > 0 else 0.0
        self.imb += self.a_imb * (inst - self.imb)

    def _compute_target(self, step, pos):
        if step < self.warmup or self.ema_fast is None:
            return 0
        scale = max(self.vol, 1e-9) * math.sqrt(200.0)
        z = (self.ema_fast - self.ema_slow) / scale
        score = 0.75 * math.tanh(z) + 0.25 * math.tanh(4.0 * self.imb)
        raw = score * self.cap
        tgt = int(round(raw / 5.0)) * 5

        # hysteresis on small signals keeps the position from chattering
        if abs(score) < 0.12:
            tgt = 0 if abs(self.target) <= 10 else int(round(self.target * 0.98))

        cur_sign = 1 if pos > 0 else (-1 if pos < 0 else 0)
        if cur_sign != self.hold_sign:
            self.hold_sign = cur_sign
            self.hold_start = step
        held = step - self.hold_start

        # minimum holding: don't reverse before ~300 steps unless the signal is strong
        if cur_sign != 0 and held < self.min_hold and abs(score) < 0.6:
            if cur_sign > 0:
                tgt = max(tgt, 0)
            else:
                tgt = min(tgt, 0)

        # maximum holding: decay toward flat after ~1500 steps in the same direction
        if cur_sign != 0 and held > self.max_hold:
            decay = max(0.0, 1.0 - (held - self.max_hold) / 300.0)
            tgt = int(round(tgt * decay))
            if cur_sign > 0:
                tgt = min(tgt, pos)
            else:
                tgt = max(tgt, pos)

        return max(-self.cap, min(self.cap, tgt))

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        if mid <= 0:
            return []

        if pos != self.last_pos:
            self.last_change_step = step
            self.last_pos = pos
        idle = step - self.last_change_step

        self._update_signal(obs)
        self.target = self._compute_target(step, pos)

        t = self.tick
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not bb or bb <= 0:
            bb = mid - t
        if not ba or ba <= 0:
            ba = mid + t
        bb = float(bb)
        ba = float(ba)
        spread = ba - bb
        inside = spread > 1.5 * t
        buy_px = round(bb + t, 2) if inside else round(bb, 2)
        sell_px = round(ba - t, 2) if inside else round(ba, 2)
        if buy_px >= sell_px:
            buy_px = round(bb, 2)
            sell_px = round(ba, 2)

        orders = []
        diff = self.target - pos

        if abs(diff) > 2:
            # move toward target in small increments
            q = min(abs(diff), 3 if abs(diff) < 20 else 5, self.max_qty)
            side = "buy" if diff > 0 else "sell"
            px = buy_px if diff > 0 else sell_px
            orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
            if idle >= 2 or abs(diff) > 30:
                mq = min(abs(diff), 2)
                orders.append({"side": side, "type": "market", "qty": int(mq)})
            # small opposite quote to harvest spread while staying near target path
            opp = "sell" if diff > 0 else "buy"
            opp_px = round(ba + t, 2) if diff > 0 else round(bb - t, 2)
            if opp_px > 0:
                orders.append({"side": opp, "type": "limit", "price": opp_px, "qty": 1})
        else:
            # at target: two-sided small quotes around the target position
            lean = diff  # -2..2
            bq = 1 + (1 if lean > 0 else 0)
            sq = 1 + (1 if lean < 0 else 0)
            if pos + bq <= self.max_pos:
                orders.append({"side": "buy", "type": "limit", "price": buy_px, "qty": int(bq)})
            if pos - sq >= -self.max_pos:
                orders.append({"side": "sell", "type": "limit", "price": sell_px, "qty": int(sq)})
            if idle >= 2:
                if diff != 0:
                    d = 1 if diff > 0 else -1
                else:
                    d = self.flip
                    self.flip = -self.flip
                if abs(pos + d) <= self.max_pos:
                    orders.append({"side": "buy" if d > 0 else "sell",
                                   "type": "market", "qty": 1})

        clean = []
        for o in orders[: self.max_orders]:
            q = int(min(max(o["qty"], 0), self.max_qty))
            if q <= 0:
                continue
            o["qty"] = q
            if o["type"] == "limit":
                if not (o["price"] > 0) or not math.isfinite(o["price"]):
                    continue
                o["price"] = round(o["price"], 2)
            clean.append(o)
        return clean
