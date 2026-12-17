# Strategy: Short-horizon overshoot fader that sells sharp vol-normalised spikes above a fast EMA (and buys dips) when the book shows exhaustion, then exits within 1-10 steps on reversion, a stop or a time limit, quoting passively when there is no signal.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.ema = None
        self.vol = None
        self.last_mid = None
        self.n = 0
        self.pos_sign = 0
        self.pos_start = 0
        self.entry_mid = 0.0
        self.max_hold = 6
        self.cooldown_until = -1
        self.last_change_step = 0
        self.prev_pos = 0

    def _orders(self, side, qty, otype, price=None):
        out = []
        qty = int(qty)
        while qty > 0 and len(out) < self.max_orders:
            q = min(qty, self.max_qty)
            o = {"side": side, "type": otype, "qty": q}
            if otype == "limit":
                o["price"] = round(price, 2)
            out.append(o)
            qty -= q
        return out

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(obs.get("best_ask", 0.0) or 0.0)
        if mid <= 0:
            if bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            else:
                return []
        if bb <= 0:
            bb = mid - self.tick
        if ba <= 0 or ba <= bb:
            ba = bb + self.tick

        if pos != self.prev_pos:
            self.last_change_step = step
        self.prev_pos = pos

        # --- state updates ---
        if self.ema is None:
            self.ema = mid
            self.vol = max(self.tick, 0.5 * (ba - bb))
            self.last_mid = mid
        d = abs(mid - self.last_mid)
        self.vol = 0.94 * self.vol + 0.06 * max(d, 0.25 * self.tick)
        self.vol = max(self.vol, 0.5 * self.tick)
        alpha = 2.0 / (6 + 1)
        dev = mid - self.ema  # deviation from fast EMA before updating it
        self.ema += alpha * (mid - self.ema)
        self.last_mid = mid
        self.n += 1

        z = dev / (self.vol * 1.7)

        # top-of-book imbalance (used as exhaustion confirmation, not direction)
        bq = sum(float(q) for _, q in bids[:3]) if bids else 0.0
        aq = sum(float(q) for _, q in asks[:3]) if asks else 0.0
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        # position age tracking
        sgn = (pos > 0) - (pos < 0)
        if sgn != self.pos_sign:
            if sgn != 0:
                self.pos_start = step
                self.entry_mid = mid
            self.pos_sign = sgn
        age = step - self.pos_start if sgn != 0 else 0

        orders = []
        if self.n < 8:
            q = 2
            orders += self._orders("buy", q, "limit", bb)
            orders += self._orders("sell", q, "limit", ba)
            return orders

        # --- exits ---
        if sgn != 0:
            adverse = (self.entry_mid - mid) * sgn
            stop = adverse > max(3.0 * self.vol, 3 * self.tick) * 1.5
            timeout = age >= self.max_hold
            reverted = (sgn > 0 and z > 0.15) or (sgn < 0 and z < -0.15)
            if stop or timeout:
                if stop:
                    self.cooldown_until = step + 2
                side = "sell" if pos > 0 else "buy"
                return self._orders(side, abs(pos), "market")
            if reverted:
                # take profit: half aggressively, rest joined passively
                side = "sell" if pos > 0 else "buy"
                h = max(1, abs(pos) // 2)
                orders += self._orders(side, h, "market")
                rest = abs(pos) - h
                if rest > 0:
                    px = ba if side == "sell" else bb
                    orders += self._orders(side, rest, "limit", px)
                return orders

        # --- entries: fade overshoots ---
        idle = step - self.last_change_step
        thresh = 1.3 if idle < 3 else 0.8
        az = abs(z)
        if step >= self.cooldown_until and az > thresh:
            dirn = -1 if z > 0 else 1
            # exhaustion: book leaning against the move strengthens the fade
            confirm = 1.0 + 0.6 * max(0.0, dirn * imb)
            size = int(round(min(1.0, 0.25 * (az - thresh + 0.6) * confirm) * self.max_pos))
            size = max(size, 5)
            target = dirn * size
            diff = target - pos
            if diff * dirn > 0:
                if sgn == 0 or sgn != dirn:
                    self.max_hold = int(min(10, max(2, round(2 + 2.0 * az))))
                side = "buy" if diff > 0 else "sell"
                qty = abs(diff)
                if az > thresh + 0.8:
                    orders += self._orders(side, qty, "market")
                else:
                    m = max(1, qty // 2)
                    orders += self._orders(side, m, "market")
                    px = bb if side == "buy" else ba
                    orders += self._orders(side, qty - m, "limit", px)
                return orders

        # --- no signal: passive quotes, skewed to unwind inventory ---
        base = 3
        if pos > 0:
            orders += self._orders("sell", min(abs(pos), 10), "limit", ba)
            if pos < self.max_pos // 4:
                orders += self._orders("buy", 1, "limit", bb)
        elif pos < 0:
            orders += self._orders("buy", min(abs(pos), 10), "limit", bb)
            if -pos < self.max_pos // 4:
                orders += self._orders("sell", 1, "limit", ba)
        else:
            if idle >= 4:
                # avoid long idle stretches: small aggressive probe in fade direction
                side = "sell" if z > 0 else "buy"
                orders += self._orders(side, base, "market")
                self.max_hold = 3
            else:
                orders += self._orders("buy", base, "limit", bb)
                orders += self._orders("sell", base, "limit", ba)
        return orders
