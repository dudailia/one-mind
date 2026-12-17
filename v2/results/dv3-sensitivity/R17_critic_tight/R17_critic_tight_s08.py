# Strategy: Adaptive variance-ratio regime trader that estimates online whether 8-step mid-price moves are persistent or anti-persistent relative to 1-step noise, follows the volatility-normalized 8-step move when the variance ratio is above one and fades it when below, and executes with touch-joining limits, market orders for large gaps, and small forced trades whenever it has been idle.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.k = 8
        self.alpha = 2.0 / (200.0 + 1.0)
        self.mids = []
        self.v1 = None
        self.vk = None
        self.last_pos = 0
        self.idle = 0
        self.toggle = 1
        self.tgt_smooth = 0.0

    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _clip_qty(self, side, qty, pos):
        if side == "buy":
            room = self.maxp - pos
        else:
            room = self.maxp + pos
        q = int(min(qty, self.maxq, max(room, 0)))
        return q

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        pos = int(obs.get("position", 0))
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")
        if mid is None or not (mid == mid) or mid <= 0:
            if bb and ba and bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            elif self.mids:
                mid = self.mids[-1]
            else:
                return []
        mid = float(mid)

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]
        n = len(self.mids)
        k = self.k
        a = self.alpha

        if n > 1:
            r = (self.mids[-1] - self.mids[-2]) / self.tick
            r2 = r * r
            self.v1 = r2 if self.v1 is None else (1 - a) * self.v1 + a * r2
        if n > k:
            R = (self.mids[-1] - self.mids[-1 - k]) / self.tick
            R2 = R * R
            self.vk = R2 if self.vk is None else (1 - a) * self.vk + a * R2

        target = 0.0
        if n > 40 and self.v1 is not None and self.vk is not None and self.v1 > 1e-9:
            vr = self.vk / (k * self.v1)
            regime = math.tanh(4.0 * (vr - 1.0))
            sig = math.sqrt(self.v1) * math.sqrt(k)
            m = ((self.mids[-1] - self.mids[-1 - k]) / self.tick) / (sig + 1e-9)
            raw = 0.9 * self.maxp * regime * math.tanh(0.8 * m)
            self.tgt_smooth = 0.6 * self.tgt_smooth + 0.4 * raw
            target = self.tgt_smooth
        target = int(round(max(-self.maxp, min(self.maxp, target))))

        orders = []
        have_book = bb is not None and ba is not None and bb > 0 and ba > 0 and ba > bb
        diff = target - pos

        if abs(diff) >= 6 or (abs(diff) >= 1 and (self.idle >= 2 or not have_book)):
            side = "buy" if diff > 0 else "sell"
            remaining = abs(diff)
            cnt = 0
            while remaining > 0 and cnt < 3 and len(orders) < self.maxo:
                q = self._clip_qty(side, remaining, pos + (sum(o["qty"] for o in orders if o["side"] == "buy") - sum(o["qty"] for o in orders if o["side"] == "sell")))
                if q <= 0:
                    break
                orders.append({"side": side, "type": "market", "qty": q})
                remaining -= q
                cnt += 1
        elif abs(diff) >= 1 and have_book:
            side = "buy" if diff > 0 else "sell"
            q = self._clip_qty(side, abs(diff), pos)
            if q > 0:
                if side == "buy":
                    px = bb + self.tick if (ba - bb) > 1.5 * self.tick else bb
                else:
                    px = ba - self.tick if (ba - bb) > 1.5 * self.tick else ba
                orders.append({"side": side, "type": "limit", "price": self._rt(px), "qty": q})
        elif diff == 0 and self.idle >= 2:
            side = "buy" if self.toggle > 0 else "sell"
            if pos >= self.maxp - 2:
                side = "sell"
            elif pos <= -self.maxp + 2:
                side = "buy"
            q = self._clip_qty(side, 2, pos)
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": q})
            self.toggle = -self.toggle

        # small passive quotes on both sides to keep inventory turning over
        if have_book and len(orders) < self.maxo - 1:
            skew = (target - pos) / max(1.0, float(self.maxp))
            bq = self._clip_qty("buy", 2 + (1 if skew > 0.05 else 0), pos)
            sq = self._clip_qty("sell", 2 + (1 if skew < -0.05 else 0), pos)
            if not any(o["side"] == "buy" for o in orders) and bq > 0:
                orders.append({"side": "buy", "type": "limit", "price": self._rt(bb), "qty": bq})
            if not any(o["side"] == "sell" for o in orders) and sq > 0:
                orders.append({"side": "sell", "type": "limit", "price": self._rt(ba), "qty": sq})

        return orders[: self.maxo]
