# Strategy: Builds an exponentially-decayed (~900-step) volume-at-price profile from new trade prints in trade_prices/trade_volumes, then FADES the mid's distance from the profile's point of control (highest-volume price), scaled by the value-area width and pushed harder when price sits in a thinly-traded (rejected) price zone, holding each reversion view for roughly 300-1500 steps while adjusting size in small steps via skewed passive quotes and small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxpos = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxorders = int(params.get("max_orders_per_tick", 10))
        self.hist = {}
        self.g = 1.0
        self.decay = 1.0 - 1.0 / 900.0
        self.prev_trades = None
        self.bin = None
        self.avg_size = 1.0
        self.core_s = 0.0
        self.n = 0
        self.total_w = 0.0

    def _idx(self, p):
        return int(round(p / self.bin))

    def _new_trades(self, cur):
        prev = self.prev_trades
        if prev is None:
            return cur
        n = len(cur)
        m = len(prev)
        for s in range(0, m + 1):
            ov = m - s
            if ov <= 0:
                return cur
            if ov <= n and cur[:ov] == prev[s:]:
                return cur[ov:]
        return cur

    def _rescale(self):
        inv = 1.0 / self.g
        newh = {}
        for k, v in self.hist.items():
            nv = v * inv
            if nv > 1e-4:
                newh[k] = nv
        self.hist = newh
        self.g = 1.0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        mid = obs.get("mid")
        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)
        self.n += 1
        tick = self.tick
        if self.bin is None:
            self.bin = max(tick, round(mid * 0.0004 / tick) * tick)

        prices = obs.get("trade_prices") or []
        vols = obs.get("trade_volumes") or []
        cur = list(zip([float(p) for p in prices], [float(v) for v in vols]))
        new = self._new_trades(cur)
        self.prev_trades = cur

        # decay via growing weight
        self.g /= self.decay
        for p, v in new:
            if p > 0 and np.isfinite(p):
                a = abs(v)
                self.avg_size += 0.02 * (a - self.avg_size)
                k = self._idx(p)
                self.hist[k] = self.hist.get(k, 0.0) + a * self.g
        # time-at-price contribution keeps profile alive in quiet periods
        k = self._idx(mid)
        self.hist[k] = self.hist.get(k, 0.0) + 0.3 * max(self.avg_size, 0.5) * self.g
        if self.g > 1e6:
            self._rescale()
        if len(self.hist) > 1500:
            self._rescale()
            # keep only bins near the current price
            kc = self._idx(mid)
            self.hist = {kk: vv for kk, vv in self.hist.items() if abs(kk - kc) < 600}

        target = 0.0
        slope_term = 0.0
        if self.n > 150 and len(self.hist) >= 3:
            keys = list(self.hist.keys())
            kmin = min(keys)
            kmax = max(keys)
            L = kmax - kmin + 1
            if L <= 1500:
                arr = np.zeros(L + 4)
                for kk, vv in self.hist.items():
                    arr[kk - kmin + 2] = vv
                sm = np.convolve(arr, np.array([1.0, 2.0, 3.0, 2.0, 1.0]) / 9.0, mode="same")
                off = kmin - 2
                total = sm.sum()
                if total > 0:
                    poc = int(np.argmax(sm))
                    # value area: 70% of volume around POC
                    lo = poc
                    hi = poc
                    acc = sm[poc]
                    goal = 0.7 * total
                    N = len(sm)
                    while acc < goal and (lo > 0 or hi < N - 1):
                        left = sm[lo - 1] if lo > 0 else -1.0
                        right = sm[hi + 1] if hi < N - 1 else -1.0
                        if right >= left:
                            hi += 1
                            acc += sm[hi]
                        else:
                            lo -= 1
                            acc += sm[lo]
                    poc_price = (poc + off) * self.bin
                    half_w = 0.5 * (hi - lo) * self.bin
                    half_w = max(half_w, 4 * tick, 3 * self.bin)
                    dev = (mid - poc_price) / half_w
                    i = self._idx(mid) - off
                    if 0 <= i < N:
                        rho = sm[i] / sm[poc] if sm[poc] > 0 else 0.0
                        il = max(i - 1, 0)
                        ir = min(i + 1, N - 1)
                        slope = (sm[ir] - sm[il]) / (sm[i] + 1e-9 + 0.05 * sm[poc])
                        slope_term = 3.0 * math.tanh(slope)
                    else:
                        rho = 0.0
                    rho = min(max(rho, 0.0), 1.0)
                    strength = 0.5 + 0.7 * (1.0 - rho)
                    core = -math.tanh(1.1 * dev) * strength * 0.85 * self.maxpos
                    self.core_s += (core - self.core_s) / 60.0
        target = self.core_s + slope_term
        target = max(-self.maxpos, min(self.maxpos, target))

        pos = int(obs.get("position", 0))
        d = target - pos
        orders = []

        # aggressive correction in small steps when far from target
        if abs(d) >= 4:
            q = min(3, int(abs(d)) - 2, self.maxq)
            if q > 0:
                if d > 0 and pos + q <= self.maxpos:
                    orders.append({"side": "buy", "type": "market", "qty": q})
                    pos += q
                elif d < 0 and pos - q >= -self.maxpos:
                    orders.append({"side": "sell", "type": "market", "qty": q})
                    pos -= q
                d = target - pos

        # skewed passive quotes at/inside the touch
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if bb is not None and ba is not None and np.isfinite(bb) and np.isfinite(ba) and ba > bb > 0:
            spread = ba - bb
            bp = bb
            ap = ba
            if spread >= 3 * tick - 1e-9:
                bp = bb + tick
                ap = ba - tick
            bq = int(round(2 + d / 3.0))
            aq = int(round(2 - d / 3.0))
            bq = max(0, min(5, bq, self.maxq, self.maxpos - pos))
            aq = max(0, min(5, aq, self.maxq, self.maxpos + pos))
            if bq > 0 and len(orders) < self.maxorders:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(round(bp / tick) * tick, 2), "qty": bq})
            if aq > 0 and len(orders) < self.maxorders:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(round(ap / tick) * tick, 2), "qty": aq})
        elif abs(d) >= 1 and not orders:
            q = min(2, int(abs(d)))
            side = "buy" if d > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": q})
        return orders
