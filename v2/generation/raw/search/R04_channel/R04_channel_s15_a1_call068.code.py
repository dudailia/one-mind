# Strategy: Trades in the direction of recent order-flow imbalance (buyer- vs seller-initiated signed trade volume), sizing a target position by the recency-weighted imbalance and moving toward it with market and passive limit orders, plus forced small adjustments so it never sits idle.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.last_pos = None
        self.idle = 0
        self.ema_sig = 0.0
        self.flip = 1

    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _signal(self, vols):
        n = len(vols)
        if n == 0:
            return 0.0
        v = np.asarray(vols, dtype=float)
        v = np.where(np.isfinite(v), v, 0.0)
        w = 0.88 ** np.arange(n)[::-1]
        den_f = float(np.sum(w * np.abs(v)))
        fast = float(np.sum(w * v)) / den_f if den_f > 0 else 0.0
        den_s = float(np.sum(np.abs(v)))
        slow = float(np.sum(v)) / den_s if den_s > 0 else 0.0
        k = min(10, n)
        rv = v[-k:]
        den_r = float(np.sum(np.abs(rv)))
        recent = float(np.sum(rv)) / den_r if den_r > 0 else 0.0
        return 0.45 * fast + 0.35 * recent + 0.20 * slow

    def _clamp_qty(self, side, qty, pos):
        if side == "buy":
            room = self.max_pos - pos
        else:
            room = self.max_pos + pos
        return int(max(0, min(qty, room)))

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        pos = int(obs.get("position", 0))
        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        mid = float(obs.get("mid", 0.0) or 0.0)
        best_bid = obs.get("best_bid", None)
        best_ask = obs.get("best_ask", None)
        try:
            best_bid = float(best_bid)
            best_ask = float(best_ask)
        except Exception:
            best_bid = best_ask = None
        if best_bid is None or not math.isfinite(best_bid) or best_bid <= 0:
            best_bid = mid - self.tick
        if best_ask is None or not math.isfinite(best_ask) or best_ask <= 0:
            best_ask = mid + self.tick
        if not math.isfinite(mid) or mid <= 0:
            mid = 0.5 * (best_bid + best_ask)
        if mid <= 0:
            return []

        prices = obs.get("trade_prices", []) or []
        ref = float(np.mean(prices)) if len(prices) > 0 else mid
        if not math.isfinite(ref) or ref <= 0:
            ref = mid
        lo_band = ref * 0.955
        hi_band = ref * 1.045

        sig = self._signal(obs.get("trade_volumes", []) or [])
        self.ema_sig = 0.5 * self.ema_sig + 0.5 * sig
        s = self.ema_sig

        # Target position from flow imbalance (small dead zone)
        if abs(s) < 0.05:
            target = 0
        else:
            target = int(round(self.max_pos * max(-1.0, min(1.0, 1.6 * s))))

        # Risk control: if spread is very wide, scale down target
        spread = best_ask - best_bid
        if spread > 0 and spread / mid > 0.01:
            target = int(target * 0.5)

        diff = target - pos
        orders = []

        def add(side, typ, qty, price=None):
            if len(orders) >= self.max_orders:
                return
            q = self._clamp_qty(side, int(qty), pos + sum(
                (o["qty"] if o["side"] == "buy" else -o["qty"]) for o in orders if o["type"] == "market"))
            q = min(q, self.max_qty)
            if q <= 0:
                return
            o = {"side": side, "type": typ, "qty": int(q)}
            if typ == "limit":
                p = min(max(price, lo_band), hi_band)
                o["price"] = self._rt(p)
            orders.append(o)

        side = "buy" if diff > 0 else "sell"
        ad = abs(diff)

        if ad >= 10:
            # Strong deviation: take liquidity aggressively
            remaining = min(ad, 2 * self.max_qty)
            while remaining > 0 and len(orders) < self.max_orders:
                q = min(remaining, self.max_qty)
                add(side, "market", q)
                remaining -= q
            rest = ad - min(ad, 2 * self.max_qty)
            if rest > 0:
                px = best_bid if side == "buy" else best_ask
                add(side, "limit", min(rest, self.max_qty), px)
        elif ad > 0:
            if self.idle >= 1:
                add(side, "market", min(ad, 5))
                if ad > 5:
                    px = best_bid if side == "buy" else best_ask
                    add(side, "limit", ad - 5, px)
            else:
                # Passive join, slightly improved if spread allows
                if side == "buy":
                    px = best_bid + (self.tick if spread > 2 * self.tick else 0.0)
                else:
                    px = best_ask - (self.tick if spread > 2 * self.tick else 0.0)
                add(side, "limit", ad, px)
        else:
            # At target: keep active with a small flow-aligned or alternating nudge
            if self.idle >= 1:
                if abs(s) >= 0.05:
                    nside = "buy" if s > 0 else "sell"
                else:
                    nside = "buy" if self.flip > 0 else "sell"
                    self.flip = -self.flip
                if self._clamp_qty(nside, 2, pos) <= 0:
                    nside = "sell" if nside == "buy" else "buy"
                add(nside, "market", 2)
            else:
                # Light passive quotes skewed by flow
                q_b = 3 if s > 0 else 1
                q_a = 3 if s < 0 else 1
                add("buy", "limit", q_b, best_bid)
                add("sell", "limit", q_a, best_ask)

        return orders
