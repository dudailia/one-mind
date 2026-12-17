# Strategy: Trades against "absorbed" order flow (heavy aggressive volume that fails to move price), leans on deep-book (levels 2-5) depth asymmetry rather than top-of-book, and fades moves near the exchange's 5% price-band edge, executing one-sidedly with passive inside-spread orders and escalating to market orders when idle.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.ref_len = 300
        self.ref_buf = np.zeros(self.ref_len)
        self.ref_n = 0
        self.ref_i = 0
        self.vol_ema = None
        self.last_pos = 0
        self.idle = 0
        self.sig_ema = 0.0
        self.last_mid = None

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _safe(self, x, default):
        try:
            x = float(x)
            if math.isnan(x) or math.isinf(x) or x <= 0:
                return default
            return x
        except Exception:
            return default

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        pos = int(obs.get("position", 0))
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        mid = self._safe(obs.get("mid"), self.last_mid)
        if mid is None:
            return []
        self.last_mid = mid
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        best_bid = self._safe(obs.get("best_bid"), mid - self.tick)
        best_ask = self._safe(obs.get("best_ask"), mid + self.tick)
        if best_ask <= best_bid:
            best_ask = best_bid + self.tick
        spread = max(best_ask - best_bid, self.tick)

        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        m = min(len(tp), len(tv))
        tp = np.asarray(tp[-m:], dtype=float) if m > 0 else np.zeros(0)
        tv = np.asarray(tv[-m:], dtype=float) if m > 0 else np.zeros(0)

        # --- reference price estimate (exchange band anchor) ---
        step_px = float(np.mean(tp[-5:])) if m > 0 else mid
        if not np.isfinite(step_px) or step_px <= 0:
            step_px = mid
        self.ref_buf[self.ref_i] = step_px
        self.ref_i = (self.ref_i + 1) % self.ref_len
        self.ref_n = min(self.ref_n + 1, self.ref_len)
        ref = float(np.mean(self.ref_buf[: self.ref_n]))

        # --- 1. absorption signal: big net flow with little price response ---
        absorb = 0.0
        if m >= 6:
            w = min(20, m)
            f = tv[-w:]
            p = tp[-w:]
            av = float(np.mean(np.abs(f))) + 1e-9
            if self.vol_ema is None:
                self.vol_ema = av
            else:
                self.vol_ema = 0.95 * self.vol_ema + 0.05 * av
            net = float(np.sum(f))
            scale = self.vol_ema * math.sqrt(w) * 1.5 + 1e-9
            flow = math.tanh(net / scale)
            dp = float(p[-1] - p[0])
            sgn = 1.0 if net > 0 else (-1.0 if net < 0 else 0.0)
            push = max(0.0, dp * sgn) / (2.0 * spread)
            # flow was absorbed -> side the passive absorber
            absorb = -flow * math.exp(-push)

        # --- 2. deep-book asymmetry (ignore top level) ---
        deep = 0.0
        try:
            bq = sum(float(q) for _, q in bids[1:5])
            aq = sum(float(q) for _, q in asks[1:5])
            tq = bq + aq
            if tq > 0:
                deep = (bq - aq) / tq
        except Exception:
            deep = 0.0

        # --- 3. band-edge fade: moves near the 5% band get capped ---
        band = 0.0
        if self.ref_n >= 40 and ref > 0:
            z = (mid - ref) / (0.05 * ref)
            if abs(z) > 0.35:
                band = -math.copysign(min(1.0, (abs(z) - 0.35) / 0.4), z)

        raw = 0.55 * absorb + 0.30 * deep + 0.70 * band
        self.sig_ema = 0.6 * self.sig_ema + 0.4 * raw
        s = max(-1.0, min(1.0, self.sig_ema * 1.6))
        target = int(round(s * self.max_pos))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        orders = []
        # forced activity when idle and already at target
        if diff == 0 and self.idle >= 2:
            d = 1 if s > 0 else (-1 if s < 0 else (-1 if pos > 0 else 1))
            if abs(pos + 2 * d) > self.max_pos:
                d = -d
            diff = 2 * d

        if diff == 0:
            return []

        side = "buy" if diff > 0 else "sell"
        qty = min(self.max_qty, abs(diff))
        room = self.max_pos - pos if side == "buy" else self.max_pos + pos
        qty = min(qty, max(0, room))
        if qty <= 0:
            return []

        urgent = abs(diff) >= 25 or self.idle >= 2
        if urgent:
            orders.append({"side": side, "type": "market", "qty": int(qty)})
            rem = min(self.max_qty, abs(diff) - qty, max(0, room - qty))
            if rem > 0 and len(orders) < self.max_orders:
                orders.append(self._passive(side, rem, best_bid, best_ask, spread))
        else:
            orders.append(self._passive(side, qty, best_bid, best_ask, spread))
        return orders

    def _passive(self, side, qty, bb, ba, spread):
        if side == "buy":
            px = bb + self.tick if spread > 1.5 * self.tick else bb
            px = min(px, ba - self.tick)
        else:
            px = ba - self.tick if spread > 1.5 * self.tick else ba
            px = max(px, bb + self.tick)
        return {"side": side, "type": "limit", "price": self._rp(px), "qty": int(qty)}
