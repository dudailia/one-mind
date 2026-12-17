# Strategy: Liquidity-gradient trader that measures how far price must travel to absorb fixed share quantities on each side of the 5-level book, smooths and z-scores that bid/ask cost-to-walk asymmetry over a ~15-step horizon, and steers a continuous position toward the thin side of the book using mostly passive touch-joining limit orders with small catch-up market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.alpha = 2.0 / (15.0 + 1.0)
        self.ema = None
        self.hist = []
        self.hist_len = 150
        self.last_pos = None
        self.idle = 0
        self.depths = (15.0, 40.0)

    def _walk(self, levels, q, ref):
        # Average distance (in ticks) from ref needed to absorb q shares.
        remaining = q
        cost = 0.0
        last_d = 0.0
        for lv in levels:
            try:
                p = float(lv[0])
                s = float(lv[1])
            except Exception:
                continue
            if s <= 0:
                continue
            d = abs(p - ref) / self.tick
            last_d = d
            take = s if s < remaining else remaining
            cost += take * d
            remaining -= take
            if remaining <= 0:
                break
        if remaining > 0:
            # Book too thin: charge remaining shares beyond the visible depth.
            cost += remaining * (last_d + 3.0)
        return cost / q

    def _signal(self, obs):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        if not bids or not asks:
            return None
        mid = float(obs.get("mid", 0.0) or 0.0)
        if mid <= 0:
            try:
                mid = 0.5 * (float(bids[0][0]) + float(asks[0][0]))
            except Exception:
                return None
        vals = []
        for q in self.depths:
            wa = self._walk(asks, q, mid)
            wb = self._walk(bids, q, mid)
            den = wa + wb
            if den > 1e-9:
                # Positive -> asks thin (costly to walk) -> expect upward drift.
                vals.append((wa - wb) / den)
        if not vals:
            return None
        return float(np.mean(vals))

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        pos = int(obs.get("position", 0) or 0)
        if self.last_pos is None or pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        s = self._signal(obs)
        if s is not None:
            self.ema = s if self.ema is None else self.ema + self.alpha * (s - self.ema)
            self.hist.append(self.ema)
            if len(self.hist) > self.hist_len:
                self.hist.pop(0)

        if self.ema is None:
            return []

        if len(self.hist) >= 30:
            arr = np.asarray(self.hist)
            mu = float(arr.mean())
            sd = float(arr.std())
            if sd < 1e-6:
                sd = 1e-6
            z = (self.ema - mu) / sd
        else:
            z = self.ema / 0.15

        conv = math.tanh(z / 1.5)
        target = int(round(conv * 0.85 * self.max_pos))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)
        if best_bid <= 0 or best_ask <= 0 or best_ask <= best_bid:
            return []
        spread_ticks = int(round((best_ask - best_bid) / self.tick))

        orders = []

        # Force activity if idle: small market nudge toward target (or toward
        # the current signal direction if already on target).
        if self.idle >= 2:
            direction = 0
            if diff != 0:
                direction = 1 if diff > 0 else -1
            else:
                direction = 1 if conv > 0 else (-1 if conv < 0 else (-1 if pos > 0 else 1))
                if abs(pos + direction) > self.max_pos:
                    direction = -direction
            q = min(self.max_q, max(1, min(3, abs(diff) if diff != 0 else 1)))
            orders.append({"side": "buy" if direction > 0 else "sell",
                           "type": "market", "qty": int(q)})
            if diff != 0:
                diff -= direction * q
                if diff == 0 or (diff > 0) != (direction > 0):
                    return orders

        if diff == 0:
            return orders

        side = "buy" if diff > 0 else "sell"
        need = abs(diff)

        # Large gap: take some liquidity immediately.
        if need >= 30 and len(orders) < self.max_orders:
            q = min(self.max_q, need // 3)
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": int(q)})
                need -= q

        # Remainder: passive at the touch, improving by one tick if spread allows.
        while need > 0 and len(orders) < self.max_orders and len(orders) < 4:
            q = min(self.max_q, need)
            if side == "buy":
                px = best_bid + self.tick if spread_ticks >= 2 else best_bid
            else:
                px = best_ask - self.tick if spread_ticks >= 2 else best_ask
            px = round(round(px / self.tick) * self.tick, 2)
            orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
            need -= q

        return orders
