# Strategy: Builds a decaying volume-at-price profile from tape prints (~200-step memory) and fades the mid back toward the profile's high-volume point of control while inside the value area, but follows breakouts once fresh volume is accepted beyond the value-area edge, with positions typically held ~30-80 steps and resized smoothly every step.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.bucket = self.tick * 2.0
        self.decay = 0.995
        self.growth = 1.0
        self.profile = {}
        self.prev_trades = []
        self.recent = []          # list of per-step lists of (price, abs_vol)
        self.recent_len = 30
        self.total_seen = 0.0
        self.target_s = 0.0
        self.steps_seen = 0

    def _new_trades(self, cur):
        prev = self.prev_trades
        if not prev:
            return cur
        if cur == prev:
            return []
        k = min(len(prev), len(cur))
        while k > 0:
            if prev[-k:] == cur[:k]:
                return cur[k:]
            k -= 1
        return cur

    def _add_volume(self, price, vol):
        b = int(round(price / self.bucket))
        self.profile[b] = self.profile.get(b, 0.0) + vol * self.growth

    def _renorm(self):
        g = self.growth
        newp = {}
        for b, v in self.profile.items():
            nv = v / g
            if nv > 1e-4:
                newp[b] = nv
        self.profile = newp
        self.growth = 1.0

    def on_tick(self, obs: dict) -> list:
        self.steps_seen += 1
        mid = float(obs.get("mid", 0.0))
        pos = int(obs.get("position", 0))
        prices = obs.get("trade_prices", []) or []
        vols = obs.get("trade_volumes", []) or []
        n = min(len(prices), len(vols))
        cur = [(float(prices[i]), float(vols[i])) for i in range(n)]

        new = self._new_trades(cur)
        self.prev_trades = cur

        # decay via lazy growth factor
        self.growth /= self.decay
        if self.growth > 1e6:
            self._renorm()

        step_list = []
        for p, v in new:
            av = abs(v)
            if av <= 0 or p <= 0:
                continue
            self._add_volume(p, av)
            step_list.append((p, av))
            self.total_seen += av
        self.recent.append(step_list)
        if len(self.recent) > self.recent_len:
            self.recent.pop(0)

        if len(self.profile) > 400:
            self._renorm()

        if mid <= 0 or len(self.profile) < 3 or self.total_seen <= 0 or self.steps_seen < 15:
            return []

        keys = np.array(sorted(self.profile.keys()), dtype=float)
        w = np.array([self.profile[int(k)] for k in keys], dtype=float)
        tw = w.sum()
        if tw <= 0:
            return []
        px = keys * self.bucket
        mean = float((px * w).sum() / tw)
        var = float((w * (px - mean) ** 2).sum() / tw)
        std = max(math.sqrt(max(var, 0.0)), 3 * self.tick)

        # smoothed point of control: max of 5-bucket windowed volume
        if len(w) >= 5:
            sm = np.convolve(w, np.ones(5), mode="same")
        else:
            sm = w
        poc = float(px[int(np.argmax(sm))])
        center = 0.7 * poc + 0.3 * mean

        d = (mid - center) / std

        # value-area edges approx at +/- 1 std around center
        upper = center + std
        lower = center - std
        vol_up = 0.0
        vol_dn = 0.0
        vol_all = 0.0
        for lst in self.recent:
            for p, av in lst:
                vol_all += av
                if p > upper:
                    vol_up += av
                elif p < lower:
                    vol_dn += av
        if vol_all > 0:
            acc = (vol_up if d > 0 else vol_dn) / vol_all
        else:
            acc = 0.0

        # fade component: pull toward POC
        fade = -math.tanh(0.9 * d)
        # breakout component: follow when outside and accepted
        outside = 1.0 / (1.0 + math.exp(-4.0 * (abs(d) - 1.1)))
        acc_w = outside * min(1.0, max(0.0, (acc - 0.25) / 0.45))
        follow = math.copysign(min(1.0, 0.5 + 0.5 * acc), d)
        raw = (1.0 - acc_w) * fade + acc_w * follow
        target = raw * self.max_pos

        self.target_s = 0.85 * self.target_s + 0.15 * target
        tgt = int(round(max(-self.max_pos, min(self.max_pos, self.target_s))))
        diff = tgt - pos
        if diff == 0:
            return []

        best_bid = float(obs.get("best_bid", mid))
        best_ask = float(obs.get("best_ask", mid))
        orders = []
        remaining = abs(diff)
        side = "buy" if diff > 0 else "sell"
        price = best_ask if diff > 0 else best_bid
        if price <= 0:
            price = mid
        price = round(round(price / self.tick) * self.tick, 2)
        cnt = 0
        while remaining > 0 and cnt < min(3, self.max_orders):
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "limit", "price": price, "qty": int(q)})
            remaining -= q
            cnt += 1
        return orders
