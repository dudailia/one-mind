# Strategy: Ring jobber that spots operator accumulation from unusually large one-sided trade prints and rides behind it, buying dips toward the operator's own cost, then dumps the moment large prints flip to distribution or volume churns without price progress.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxpos = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxn = int(params.get("max_orders_per_tick", 10))
        self.prev_p = []
        self.prev_v = []
        self.sizes = []
        self.mids = []
        self.vol_slow = None
        self.vol_fast = None
        self.op = 0.0            # operator rumour score (+ buying, - selling)
        self.acc_ema = 0.0       # large buy impulse ema
        self.dist_ema = 0.0      # large sell impulse ema
        self.buy_pv = 0.0
        self.buy_v = 0.0
        self.sell_pv = 0.0
        self.sell_v = 0.0
        self.side = 0
        self.block = 0

    def _new_trades(self, P, V):
        pp, pv = self.prev_p, self.prev_v
        n, m = len(pp), len(P)
        if n == 0:
            return list(zip(P, V))
        for s in range(0, n + 1):
            L = n - s
            if L > m:
                continue
            if pp[s:] == P[:L] and pv[s:] == V[:L]:
                return list(zip(P[L:], V[L:]))
        return list(zip(P, V))

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = float(obs.get("best_bid", mid) or mid)
        ba = float(obs.get("best_ask", mid) or mid)
        if mid <= 0:
            if bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            else:
                return []
        pos = int(obs.get("position", 0))
        P = [float(x) for x in obs.get("trade_prices", [])]
        V = [float(x) for x in obs.get("trade_volumes", [])]
        new = self._new_trades(P, V)
        self.prev_p, self.prev_v = P, V

        self.mids.append(mid)
        if len(self.mids) > 300:
            self.mids = self.mids[-300:]

        # volatility in price units over ~20 steps
        if len(self.mids) > 5:
            d = np.diff(np.array(self.mids[-60:]))
            sig20 = float(np.std(d)) * math.sqrt(20.0)
        else:
            sig20 = 0.0
        sig20 = max(sig20, 3 * self.tick, 0.001 * mid)

        # unusual volume measure
        step_vol = sum(abs(v) for _, v in new)
        if self.vol_slow is None:
            self.vol_slow = step_vol + 1e-9
            self.vol_fast = step_vol
        self.vol_slow += 0.03 * (step_vol - self.vol_slow)
        self.vol_fast += 0.3 * (step_vol - self.vol_fast)
        surge = self.vol_fast / (self.vol_slow + 1e-9)

        # big-print threshold from the size history
        if len(self.sizes) >= 20:
            arr = np.array(self.sizes[-400:])
            med = float(np.median(arr))
            thr = max(2.5 * med, float(np.percentile(arr, 85)), 1.0)
        else:
            med = 1.0
            thr = float("inf")

        big_flow = 0.0
        for p, v in new:
            a = abs(v)
            if a >= thr and a > 0:
                big_flow += v
                if v > 0:
                    self.buy_pv += p * a
                    self.buy_v += a
                else:
                    self.sell_pv += p * a
                    self.sell_v += a
            self.sizes.append(a)
        if len(self.sizes) > 600:
            self.sizes = self.sizes[-600:]

        self.buy_pv *= 0.97
        self.buy_v *= 0.97
        self.sell_pv *= 0.97
        self.sell_v *= 0.97

        impulse = big_flow / thr if thr != float("inf") else 0.0
        boost = 0.5 + 0.5 * min(surge, 3.0)
        self.op = 0.93 * self.op + impulse * boost
        self.acc_ema += 0.15 * (max(impulse, 0.0) - self.acc_ema)
        self.dist_ema += 0.15 * (max(-impulse, 0.0) - self.dist_ema)
        conv = math.tanh(self.op / 3.0)

        vwap_b = self.buy_pv / self.buy_v if self.buy_v > 1e-9 else mid
        vwap_s = self.sell_pv / self.sell_v if self.sell_v > 1e-9 else mid

        # churn: heavy volume, price stuck near the extreme
        churn_top = churn_bot = False
        if len(self.mids) >= 30 and surge > 2.2:
            flat = abs(mid - self.mids[-6]) < 0.15 * sig20
            hi = max(self.mids[-30:])
            lo = min(self.mids[-30:])
            churn_top = flat and mid >= hi - 0.3 * sig20
            churn_bot = flat and mid <= lo + 0.3 * sig20

        # clear block once the rumour has cooled or flipped
        if self.block == 1 and conv < 0.2:
            self.block = 0
        if self.block == -1 and conv > -0.2:
            self.block = 0

        exit_now = False
        if self.side == 1:
            distributing = self.dist_ema > max(0.7 * self.acc_ema, 0.3)
            failed = mid < vwap_b - 2.0 * sig20
            if distributing or churn_top or failed or conv < 0.05:
                self.side = 0
                self.block = 1
                exit_now = True
        elif self.side == -1:
            covering = self.acc_ema > max(0.7 * self.dist_ema, 0.3)
            failed = mid > vwap_s + 2.0 * sig20
            if covering or churn_bot or failed or conv > -0.05:
                self.side = 0
                self.block = -1
                exit_now = True

        if self.side == 0 and not exit_now:
            if conv > 0.45 and self.block != 1:
                self.side = 1
            elif conv < -0.45 and self.block != -1:
                self.side = -1

        if self.side == 1:
            base = 40 + 60 * abs(conv)
            z = (mid - vwap_b) / sig20
            adj = max(-20.0, min(20.0, -z * 12.0))
            target = base + adj
        elif self.side == -1:
            base = 40 + 60 * abs(conv)
            z = (mid - vwap_s) / sig20
            adj = max(-20.0, min(20.0, z * 12.0))
            target = -(base + adj)
        else:
            target = 0.0 if exit_now else 25.0 * conv

        target = int(round(target / 5.0) * 5)
        target = max(-self.maxpos, min(self.maxpos, target))

        orders = []
        diff = target - pos
        if diff != 0 and (abs(diff) >= 3 or exit_now or target == 0):
            side = "buy" if diff > 0 else "sell"
            remaining = abs(diff)
            nmax = self.maxn if exit_now else min(4, self.maxn)
            while remaining > 0 and len(orders) < nmax:
                q = min(self.maxq, remaining)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                remaining -= q
        else:
            # jobber quote on the operator's side
            if bb > 0 and ba > 0 and ba > bb:
                q = 3
                if self.side >= 0 and pos + q <= self.maxpos and conv >= -0.1:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(bb, 2), "qty": q})
                if self.side <= 0 and pos - q >= -self.maxpos and conv <= 0.1:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(ba, 2), "qty": q})
        return orders
