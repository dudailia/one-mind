# Strategy: Fades exhaustion in the tape's trade-sign sequence, counting how many consecutive same-direction prints have occurred (ignoring trade sizes, book depth and mid trends) relative to the typical run length, and takes short-lived contrarian positions against unusually long runs that decay away within roughly 3-8 steps once the run stalls or breaks.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_prices = []
        self.prev_vols = []
        self.run_sign = 0
        self.run_len = 0
        self.typ_run = 2.0
        self.age = 0
        self.sig_s = 0.0
        self.n = 0

    def _new_trade_count(self, prices, vols):
        pp, pv = self.prev_prices, self.prev_vols
        n_cur = len(prices)
        if not pp:
            return n_cur
        n_prev = len(pp)
        for k in range(0, n_prev + 1):
            m = n_prev - k
            if m > n_cur:
                continue
            if m == 0:
                return n_cur
            ok = True
            for i in range(m):
                if pp[k + i] != prices[i] or pv[k + i] != vols[i]:
                    ok = False
                    break
            if ok:
                return n_cur - m
        return n_cur

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0))
        best_bid = float(obs.get("best_bid", mid))
        best_ask = float(obs.get("best_ask", mid))
        pos = int(obs.get("position", 0))
        prices = list(obs.get("trade_prices", []) or [])
        vols = list(obs.get("trade_volumes", []) or [])
        if mid <= 0 or not math.isfinite(mid):
            return []
        self.n += 1

        if len(prices) != len(vols):
            m = min(len(prices), len(vols))
            prices, vols = prices[-m:] if m else [], vols[-m:] if m else []

        k_new = self._new_trade_count(prices, vols)
        new_vols = vols[len(vols) - k_new:] if k_new > 0 else []
        self.prev_prices = prices
        self.prev_vols = vols

        # --- update run of consecutive same-sign prints (count only) ---
        extended = False
        for v in new_vols:
            try:
                fv = float(v)
            except Exception:
                continue
            s = 1 if fv > 0 else (-1 if fv < 0 else 0)
            if s == 0:
                continue
            if s == self.run_sign:
                self.run_len += 1
                extended = True
            else:
                if self.run_len > 0:
                    self.typ_run += 0.05 * (self.run_len - self.typ_run)
                    self.typ_run = max(1.2, self.typ_run)
                self.run_sign = s
                self.run_len = 1
                extended = True
        if extended:
            self.age = 0
        else:
            self.age += 1

        # --- exhaustion signal: run length beyond typical, decaying with staleness ---
        excess = max(0.0, self.run_len - 1.3 * self.typ_run)
        raw = 0.0
        if self.run_sign != 0 and self.n > 10:
            raw = -self.run_sign * math.tanh(0.45 * excess) * math.exp(-self.age / 3.0)
        self.sig_s = 0.5 * self.sig_s + 0.5 * raw
        if abs(self.sig_s) < 0.02:
            self.sig_s = 0.0

        target = int(round(self.max_pos * self.sig_s))
        target = max(-self.max_pos, min(self.max_pos, target))

        orders = []
        gap = target - pos
        if gap == 0:
            return orders
        side = "buy" if gap > 0 else "sell"
        if abs(gap) >= 2:
            remaining = abs(gap)
            while remaining > 0 and len(orders) < min(3, self.max_orders):
                q = min(self.max_qty, remaining)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                remaining -= q
        else:
            px = round(best_ask if side == "buy" else best_bid, 2)
            if px > 0:
                orders.append({"side": side, "type": "limit", "price": px, "qty": 1})
        return orders[: self.max_orders]
