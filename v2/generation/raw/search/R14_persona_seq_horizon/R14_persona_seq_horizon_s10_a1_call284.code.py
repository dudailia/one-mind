# Strategy: Agency VWAP execution desk that works alternating large parent orders (buy up to a long target, then sell down to a short target) in volume time, posting small passive child orders all day, front-loading a little when price dips below its running volume-weighted benchmark, and crossing the spread only for small catch-up slices when behind schedule and price is not running away.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        # Parent-order target size (inventory the client program delivers)
        self.T = max(10, min(90, self.max_pos - 10))
        self.dir = 1              # +1 working a buy program, -1 working a sell program
        self.start_pos = 0
        self.cum_vol = 0.0        # market volume printed since program start (volume clock)
        self.V_prog = None        # expected market volume over the life of the program
        self.prev = []
        self.first = True
        self.num = 0.0            # decayed sum of price*|volume|
        self.den = 0.0            # decayed sum of |volume|
        self.vol_rate = None      # EMA of market volume per step
        self.idle = 0
        self.last_pos = 0

    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _new_trades(self, cur):
        prev = self.prev
        lc, lp = len(cur), len(prev)
        for n in range(0, lc + 1):
            m = lc - n
            if m > lp:
                continue
            if m == 0 or cur[:m] == prev[lp - m:]:
                return cur[m:]
        return cur

    def on_tick(self, obs: dict) -> list:
        tick = self.tick
        pos = int(obs.get("position", 0))
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        mid = obs.get("mid", None)
        bb = obs.get("best_bid", None)
        ba = obs.get("best_ask", None)
        prices = list(obs.get("trade_prices", []) or [])
        vols = list(obs.get("trade_volumes", []) or [])
        n = min(len(prices), len(vols))
        prices, vols = prices[-n:] if n else [], vols[-n:] if n else []

        def ok(x):
            return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

        if not ok(mid):
            if ok(bb) and ok(ba):
                mid = 0.5 * (bb + ba)
            elif prices:
                mid = float(prices[-1])
            else:
                return []
        if not ok(bb):
            bb = mid - tick
        if not ok(ba):
            ba = mid + tick
        if ba <= bb:
            ba = bb + tick
        spread = ba - bb

        cur = list(zip(prices, vols))
        if self.first:
            new = []
            self.first = False
            for p, v in cur:
                w = abs(float(v))
                self.num += float(p) * w
                self.den += w
        else:
            new = self._new_trades(cur)
        self.prev = cur

        newvol = 0.0
        self.num *= 0.995
        self.den *= 0.995
        for p, v in new:
            w = abs(float(v))
            newvol += w
            self.num += float(p) * w
            self.den += w
        bench = self.num / self.den if self.den > 1e-9 else mid

        if self.vol_rate is None:
            if newvol > 0:
                self.vol_rate = max(1.0, newvol)
        else:
            self.vol_rate = 0.95 * self.vol_rate + 0.05 * newvol

        if len(prices) >= 5:
            sigma = float(np.std(np.asarray(prices, dtype=float)))
        else:
            sigma = 0.0
        sigma = max(sigma, 3 * tick, 0.001 * mid)

        # Program completion -> next client order on the other side
        if self.dir * pos >= self.T - 1:
            self.dir = -self.dir
            self.start_pos = pos
            self.cum_vol = 0.0
            self.V_prog = None

        d = self.dir
        Q = max(1, abs(d * self.T - self.start_pos))
        if self.V_prog is None:
            vr = self.vol_rate if self.vol_rate is not None else 2.0
            self.V_prog = max(140.0 * vr, 2.5 * Q)
        self.cum_vol += newvol

        frac = min(1.0, self.cum_vol / self.V_prog)
        filled = max(0, d * (pos - self.start_pos))
        remaining = max(0, d * self.T - pos) if d > 0 else max(0, pos + self.T)
        remaining = min(remaining, self.max_pos - d * pos)
        if remaining <= 0:
            return []

        z = (mid - bench) / sigma
        favorable = -d * z  # >0 when price is better than the benchmark for our side
        tilt = 0.15 * Q * max(-1.0, min(2.0, favorable))
        desired = max(0.0, min(float(Q), frac * Q + tilt))
        need = desired - filled

        side = "buy" if d > 0 else "sell"
        take_px = ba if d > 0 else bb
        join_px = bb if d > 0 else ba
        if spread >= 2 * tick + 1e-9:
            pass_px = join_px + d * tick
        else:
            pass_px = join_px

        orders = []
        left = int(remaining)

        # Catch-up slice: cross only when behind and not chasing a run-away price
        take_qty = 0
        if need >= 3 and favorable > -0.25:
            take_qty = min(int(need / 2) + 1, 5)
        elif self.idle >= 2 and (favorable > -1.0 or self.idle >= 4):
            take_qty = 1
        take_qty = min(take_qty, left, self.max_q)
        if take_qty > 0:
            orders.append({"side": side, "type": "limit", "price": self._rt(take_px), "qty": int(take_qty)})
            left -= take_qty

        # Working passive child order at/inside the touch
        pq = int(max(1, min(6, round(need) + 2)))
        pq = min(pq, left, self.max_q)
        if pq > 0:
            orders.append({"side": side, "type": "limit", "price": self._rt(pass_px), "qty": int(pq)})
            left -= pq

        # Resting dip-catcher a couple of ticks away: buy a little more on dips
        if left > 0 and favorable > -0.5:
            dq = min(3 if favorable > 0 else 1, left, self.max_q)
            dip_px = join_px - d * 2 * tick
            if dip_px > 0 and dq > 0:
                orders.append({"side": side, "type": "limit", "price": self._rt(dip_px), "qty": int(dq)})
                left -= dq

        return orders[: self.max_orders]
