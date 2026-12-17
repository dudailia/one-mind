# Strategy: Remembers price levels where unusually large resting depth ("liquidity walls") persisted in the 5-level book, FOLLOWS the breakout when the mid trades through a remembered wall (impulse held ~20-60 steps while it decays), and mildly FADES moves toward intact remembered walls, quoting passively around the resulting target.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mem_b = {}   # tick-price -> remembered resting bid qty
        self.mem_a = {}   # tick-price -> remembered resting ask qty
        self.avg_q = None
        self.prev_m = None
        self.brk = 0.0

    def _upd(self, mem, levels):
        seen = {}
        for p, q in levels:
            k = int(round(p / self.tick))
            seen[k] = seen.get(k, 0.0) + float(q)
        if not seen:
            return
        lo = min(seen)
        hi = max(seen)
        floor = 0.05 * self.avg_q
        for k in list(mem.keys()):
            if k in seen:
                continue
            if lo <= k <= hi:
                mem[k] *= 0.8      # visible range but empty: wall pulled/eaten
            else:
                mem[k] *= 0.99     # out of view: slow forgetting
            if mem[k] < floor:
                del mem[k]
        for k, q in seen.items():
            mem[k] = 0.85 * mem.get(k, 0.0) + 0.15 * q

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        if not bids or not asks:
            return []
        tick = self.tick
        mid = float(obs["mid"])
        m = mid / tick
        best_bid = float(obs["best_bid"])
        best_ask = float(obs["best_ask"])
        pos = int(obs.get("position", 0))

        qs = [float(q) for _, q in bids] + [float(q) for _, q in asks]
        cur = float(np.mean(qs)) if qs else 1.0
        if self.avg_q is None:
            self.avg_q = max(cur, 1e-6)
        else:
            self.avg_q = max(0.97 * self.avg_q + 0.03 * cur, 1e-6)
        avg = self.avg_q

        # Wall-break detection against memory from previous steps
        if self.prev_m is not None:
            pm = self.prev_m
            if m > pm:
                for k in list(self.mem_a.keys()):
                    if pm < k <= m:
                        s = self.mem_a[k] / avg
                        if s > 1.5:
                            self.brk += min(s, 5.0) / 3.0
                        del self.mem_a[k]
            elif m < pm:
                for k in list(self.mem_b.keys()):
                    if m <= k < pm:
                        s = self.mem_b[k] / avg
                        if s > 1.5:
                            self.brk -= min(s, 5.0) / 3.0
                        del self.mem_b[k]
        # stale levels on the wrong side of the mid
        for k in [k for k in self.mem_a if k < m - 0.5]:
            del self.mem_a[k]
        for k in [k for k in self.mem_b if k > m + 0.5]:
            del self.mem_b[k]

        self.brk *= 0.975
        self.brk = max(-2.5, min(2.5, self.brk))

        self._upd(self.mem_b, bids)
        self._upd(self.mem_a, asks)

        # Barrier from remembered intact walls near the mid
        res = 0.0
        for k, v in self.mem_a.items():
            d = k - m
            if 0 < d <= 10:
                s = v / avg
                if s > 1.3:
                    res += (s - 1.3) / (1.0 + d)
        sup = 0.0
        for k, v in self.mem_b.items():
            d = m - k
            if 0 < d <= 10:
                s = v / avg
                if s > 1.3:
                    sup += (s - 1.3) / (1.0 + d)
        bar = math.tanh(sup - res)

        sig = 0.9 * self.brk + 0.35 * bar
        target = int(round(self.max_pos * math.tanh(sig)))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        orders = []
        if diff >= 4:
            q1 = min(diff, self.max_q)
            orders.append({"side": "buy", "type": "limit", "price": round(best_ask, 2), "qty": int(q1)})
            if diff - q1 > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(best_ask + tick, 2),
                               "qty": int(min(diff - q1, self.max_q))})
        elif diff <= -4:
            q1 = min(-diff, self.max_q)
            orders.append({"side": "sell", "type": "limit", "price": round(best_bid, 2), "qty": int(q1)})
            if -diff - q1 > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(best_bid - tick, 2),
                               "qty": int(min(-diff - q1, self.max_q))})

        # Passive quotes skewed toward target
        spread_ticks = (best_ask - best_bid) / tick
        bpx = best_bid + tick if spread_ticks >= 3 else best_bid
        apx = best_ask - tick if spread_ticks >= 3 else best_ask
        if diff > -3 and pos < self.max_pos:
            bq = max(1, min(5, 2 + diff))
            orders.append({"side": "buy", "type": "limit", "price": round(bpx, 2), "qty": int(bq)})
        if diff < 3 and pos > -self.max_pos:
            aq = max(1, min(5, 2 - diff))
            orders.append({"side": "sell", "type": "limit", "price": round(apx, 2), "qty": int(aq)})

        self.prev_m = m
        return orders[: self.max_orders]
