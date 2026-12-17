# Strategy: Follows the direction of unusually large individual trade prints (block trades above the rolling 80th percentile of print size) and leans against the concurrent small-print flow, holding informed-flow positions for roughly 25-70 steps and resizing continuously as the block-vs-small divergence evolves.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev = []
        self.size_buf = np.zeros(400)
        self.size_n = 0
        self.size_i = 0
        hl = 30.0
        self.alpha = 1.0 - math.exp(-math.log(2.0) / hl)
        self.alpha_abs = 1.0 - math.exp(-math.log(2.0) / 60.0)
        self.bflow = 0.0
        self.sflow = 0.0
        self.babs = 0.0
        self.sabs = 0.0
        self.sig_smooth = 0.0

    def _new_trades(self, cur):
        prev = self.prev
        n = len(cur)
        m = len(prev)
        for s in range(m + 1):
            overlap = m - s
            if overlap > n:
                continue
            if overlap == 0 or prev[s:] == cur[:overlap]:
                return cur[overlap:]
        return cur

    def _add_size(self, a):
        self.size_buf[self.size_i] = a
        self.size_i = (self.size_i + 1) % len(self.size_buf)
        if self.size_n < len(self.size_buf):
            self.size_n += 1

    def on_tick(self, obs: dict) -> list:
        tp = obs.get("trade_prices", []) or []
        tv = obs.get("trade_volumes", []) or []
        k = min(len(tp), len(tv))
        cur = list(zip(list(tp)[-k:], list(tv)[-k:])) if k > 0 else []
        new = self._new_trades(cur)
        self.prev = cur

        # Block threshold from the rolling distribution of print sizes (before adding new prints)
        if self.size_n >= 30:
            thresh = float(np.percentile(self.size_buf[:self.size_n], 80))
        else:
            thresh = None

        b = 0.0
        s = 0.0
        for _, v in new:
            try:
                v = float(v)
            except Exception:
                continue
            a = abs(v)
            if a <= 0:
                continue
            if thresh is not None and a >= thresh and a > 0:
                b += v
            else:
                s += v
        for _, v in new:
            try:
                a = abs(float(v))
            except Exception:
                continue
            if a > 0:
                self._add_size(a)

        al = self.alpha
        aa = self.alpha_abs
        self.bflow = (1 - al) * self.bflow + al * b
        self.sflow = (1 - al) * self.sflow + al * s
        self.babs = (1 - aa) * self.babs + aa * abs(b)
        self.sabs = (1 - aa) * self.sabs + aa * abs(s)

        sig_b = self.bflow / (self.babs + 1e-9) if self.babs > 1e-9 else 0.0
        sig_s = self.sflow / (self.sabs + 1e-9) if self.sabs > 1e-9 else 0.0
        sig_b = max(-3.0, min(3.0, sig_b))
        sig_s = max(-3.0, min(3.0, sig_s))
        raw = sig_b - 0.5 * sig_s
        self.sig_smooth = 0.85 * self.sig_smooth + 0.15 * raw

        target = int(round(self.max_pos * math.tanh(1.5 * self.sig_smooth)))
        target = max(-self.max_pos, min(self.max_pos, target))

        pos = int(obs.get("position", 0))
        diff = target - pos
        if diff == 0:
            return []

        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)
        orders = []
        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)

        if remaining >= 4 or best_bid <= 0 or best_ask <= 0:
            while remaining > 0 and len(orders) < self.max_orders:
                q = min(self.max_qty, remaining)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                remaining -= q
        else:
            if side == "buy":
                px = round(best_bid, 2)
            else:
                px = round(best_ask, 2)
            orders.append({"side": side, "type": "limit", "price": float(px), "qty": int(remaining)})
        return orders
