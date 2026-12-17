# Strategy: Fast block-print follower that detects newly printed trades each step, keeps only unusually large prints (above the rolling 70th percentile of trade size), accumulates their signed relative size into a short-lived (~5-step half-life) impulse score, and trades marketable limit orders toward a target inventory that rides that impulse and quickly decays back to flat, ignoring mid-price trends, book depth and volatility.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_p = []
        self.prev_v = []
        self.size_hist = []
        self.size_cap = 500
        self.score = 0.0
        self.decay = 0.5 ** (1.0 / 5.0)
        self.abs_hist = []
        self.abs_cap = 300
        self.idle = 0
        self.last_pos = None
        self.last_dir = 1
        self.started = False

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _new_count(self, cur_p, cur_v):
        L = len(cur_p)
        P = len(self.prev_p)
        if P == 0:
            return L
        for n in range(0, L + 1):
            m = L - n
            if m > P:
                continue
            if m == 0:
                return L
            if cur_p[:m] == self.prev_p[P - m:] and cur_v[:m] == self.prev_v[P - m:]:
                return n
        return L

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(obs.get("best_ask", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        if mid <= 0 or not math.isfinite(mid):
            return []
        if bb <= 0 or ba <= 0 or ba <= bb:
            bb = mid - self.tick
            ba = mid + self.tick

        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        n = min(len(tp), len(tv))
        cur_p = [float(x) for x in list(tp)[-n:]] if n > 0 else []
        cur_v = [float(x) for x in list(tv)[-n:]] if n > 0 else []

        k = self._new_count(cur_p, cur_v)
        new_v = cur_v[len(cur_v) - k:] if k > 0 else []
        self.prev_p = cur_p
        self.prev_v = cur_v

        # decay impulse
        self.score *= self.decay

        if not self.started:
            # seed size history only, no impulse from pre-existing prints
            for v in new_v:
                if v != 0 and math.isfinite(v):
                    self.size_hist.append(abs(v))
            self.started = True
            new_v = []

        if new_v:
            if len(self.size_hist) >= 20:
                thr = float(np.percentile(np.asarray(self.size_hist), 70))
            else:
                sizes = [abs(v) for v in new_v if v != 0]
                thr = float(np.median(np.asarray(sizes))) if sizes else 1.0
            thr = max(thr, 1e-9)
            impulse = 0.0
            for v in new_v:
                if v == 0 or not math.isfinite(v):
                    continue
                a = abs(v)
                if a >= thr:
                    impulse += math.copysign(min(3.0, a / thr), v)
            self.score += impulse
            for v in new_v:
                if v != 0 and math.isfinite(v):
                    self.size_hist.append(abs(v))
            if len(self.size_hist) > self.size_cap:
                self.size_hist = self.size_hist[-self.size_cap:]

        self.abs_hist.append(abs(self.score))
        if len(self.abs_hist) > self.abs_cap:
            self.abs_hist.pop(0)
        scale = max(0.5, 1.5 * float(np.mean(np.asarray(self.abs_hist))))

        if self.score > 0.05:
            self.last_dir = 1
        elif self.score < -0.05:
            self.last_dir = -1

        target = int(round(self.max_pos * math.tanh(self.score / scale)))
        target = max(-self.max_pos, min(self.max_pos, target))
        gap = target - pos

        # stay active: small pulse in impulse direction (or away from limit)
        if abs(gap) < 2 and self.idle >= 2:
            d = self.last_dir
            if abs(pos + 2 * d) > self.max_pos:
                d = -d
            gap = 2 * d

        if gap == 0:
            return []

        side = "buy" if gap > 0 else "sell"
        remaining = min(abs(gap), 2 * self.max_qty)
        orders = []
        i = 0
        while remaining > 0 and len(orders) < min(2, self.max_orders):
            q = int(min(self.max_qty, remaining))
            if q <= 0:
                break
            if side == "buy":
                price = self._rp(ba + self.tick * i)
            else:
                price = self._rp(bb - self.tick * i)
            orders.append({"side": side, "type": "limit", "price": price, "qty": q})
            remaining -= q
            i += 1
        return orders
