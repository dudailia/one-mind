# Strategy: Detect sudden large mid-price jumps (z-scored against a robust rolling volatility and confirmed by signed trade flow), then ride them with a decaying directional target position, using market orders right after the jump, passive touch quotes while holding, a retracement stop, and small flow-driven trades to stay active between jumps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_o = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.var = None
        self.signal = 0.0
        self.jump_dir = 0
        self.jump_age = 1000
        self.anchor = None
        self.jump_mid = None
        self.last_pos = 0
        self.idle = 0

        self.z_thr = 3.0
        self.decay = 0.96

    # ---------- helpers ----------
    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _chunks(self, side, otype, qty, price, out):
        qty = int(abs(qty))
        while qty > 0 and len(out) < self.max_o:
            q = min(qty, self.max_q)
            o = {"side": side, "type": otype, "qty": int(q)}
            if otype == "limit":
                o["price"] = float(price)
            out.append(o)
            qty -= q

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        mid = obs.get("mid")
        try:
            mid = float(mid)
        except Exception:
            mid = float("nan")
        if not (math.isfinite(mid) and mid > 0):
            if self.mids:
                mid = self.mids[-1]
            else:
                return []

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        try:
            best_bid = float(best_bid)
            if not (math.isfinite(best_bid) and best_bid > 0):
                raise ValueError
        except Exception:
            best_bid = mid - self.tick
        try:
            best_ask = float(best_ask)
            if not (math.isfinite(best_ask) and best_ask > 0):
                raise ValueError
        except Exception:
            best_ask = mid + self.tick
        if best_ask <= best_bid:
            best_ask = best_bid + self.tick
        spread = best_ask - best_bid

        pos = int(obs.get("position", 0))
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]
        if len(self.mids) < 2:
            return []

        # ---- volatility (robust EWMA of 1-step log returns) ----
        r1 = math.log(mid / self.mids[-2])
        floor_sig = max(0.5 * self.tick / mid, 1e-6)
        if self.var is None:
            s0 = max(abs(r1), 0.5 * spread / mid, floor_sig)
            self.var = s0 * s0
        sigma = max(math.sqrt(self.var), floor_sig)

        # ---- jump detection over 1..3 step windows ----
        zbest, kbest = 0.0, 1
        n = len(self.mids)
        for k in (1, 2, 3):
            if n > k:
                rk = math.log(mid / self.mids[-1 - k])
                z = rk / (sigma * math.sqrt(k))
                if abs(z) > abs(zbest):
                    zbest, kbest = z, k

        # update vol with winsorized return so jumps don't inflate it
        rc = max(-4.0 * sigma, min(4.0 * sigma, r1))
        self.var = 0.97 * self.var + 0.03 * rc * rc
        self.var = max(self.var, floor_sig * floor_sig)

        # ---- trade flow ----
        tv = obs.get("trade_volumes") or []
        tv = list(tv)[-15:]
        tot = sum(abs(float(v)) for v in tv)
        flow = (sum(float(v) for v in tv) / tot) if tot > 0 else 0.0

        # ---- signal decay ----
        self.signal *= self.decay
        self.jump_age += 1
        if self.jump_age > 40:
            self.signal *= 0.92

        # ---- new jump event ----
        if abs(zbest) > self.z_thr:
            d = 1 if zbest > 0 else -1
            if flow * d > -0.25:
                strength = min(1.0 + 0.5 * (abs(zbest) - self.z_thr), 3.0)
                strength *= 1.0 + 0.5 * max(flow * d, 0.0)
                if self.jump_dir == d and self.jump_age <= 3:
                    # same ongoing jump: don't stack, just keep the strongest
                    if abs(self.signal) < strength or self.signal * d < 0:
                        self.signal = d * strength
                    self.jump_mid = mid
                else:
                    if self.signal * d < 0:
                        self.signal = d * strength
                    else:
                        self.signal += d * strength
                    self.signal = max(-4.0, min(4.0, self.signal))
                    self.anchor = self.mids[-1 - kbest]
                    self.jump_mid = mid
                    self.jump_dir = d
                    self.jump_age = 0

        # ---- retracement stop / extension ----
        if self.jump_dir != 0 and self.anchor is not None and self.jump_mid is not None:
            size = abs(self.jump_mid - self.anchor)
            if size > 0:
                move = (mid - self.jump_mid) * self.jump_dir
                if move < -0.6 * size:
                    self.signal *= 0.3
                    self.jump_dir = 0
                elif move > 0.5 * size and self.jump_age <= 15:
                    # continuation is happening: slow the decay a bit
                    self.signal /= self.decay ** 0.5

        # ---- target position ----
        jt = self.max_pos * math.tanh(0.7 * self.signal)
        tilt_w = 15.0 if abs(self.signal) < 0.5 else 6.0
        target = jt + tilt_w * flow
        target = int(round(max(-self.max_pos, min(self.max_pos, target))))
        diff = target - pos

        orders = []
        improve = spread > 1.5 * self.tick
        bid_px = self._rp(best_bid + (self.tick if improve else 0.0))
        ask_px = self._rp(best_ask - (self.tick if improve else 0.0))
        if ask_px <= bid_px:
            bid_px, ask_px = self._rp(best_bid), self._rp(best_ask)

        side = "buy" if diff > 0 else "sell"
        ad = abs(diff)

        if ad > 0 and self.jump_age <= 2:
            # fresh jump: get in now
            self._chunks(side, "market", ad, None, orders)
        elif ad >= 25:
            mkt = ad - 10
            self._chunks(side, "market", mkt, None, orders)
            self._chunks(side, "limit", ad - mkt, bid_px if side == "buy" else ask_px, orders)
        elif ad >= 1:
            if self.idle >= 2:
                m = min(ad, 5)
                self._chunks(side, "market", m, None, orders)
                if ad - m > 0:
                    self._chunks(side, "limit", ad - m, bid_px if side == "buy" else ask_px, orders)
            else:
                self._chunks(side, "limit", ad, bid_px if side == "buy" else ask_px, orders)
        else:
            # on target: quote small two-sided at the touch, skewed by flow/signal
            lean = self.signal + 2.0 * flow
            bq = 3 if lean >= 0 else 2
            aq = 3 if lean <= 0 else 2
            if pos + bq <= self.max_pos:
                self._chunks("buy", "limit", bq, bid_px, orders)
            if pos - aq >= -self.max_pos:
                self._chunks("sell", "limit", aq, ask_px, orders)
            if self.idle >= 3:
                d = 1 if lean > 0 else (-1 if lean < 0 else (1 if pos <= 0 else -1))
                if abs(pos + d) <= self.max_pos:
                    orders = [o for o in orders if o["side"] != ("buy" if d > 0 else "sell")]
                    self._chunks("buy" if d > 0 else "sell", "market", 1, None, orders)

        return orders[: self.max_o]
