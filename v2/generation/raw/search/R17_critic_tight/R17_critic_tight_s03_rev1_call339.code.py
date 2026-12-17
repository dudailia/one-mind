# Strategy: Very-short-horizon volatility-regime switcher that follows 1-3 step mid-price moves when short-term realized volatility is expanding relative to its long-run level and fades them when volatility is compressed, holding positions only a few steps via a fast-decaying signal accumulator and rebalancing with touch-joining limit orders or market orders for large gaps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.keep = 8
        self.sv = None      # short realized vol (fast EWMA of |dmid|)
        self.lv = None      # long realized vol (slow EWMA of |dmid|)
        self.sv_a = 0.25
        self.lv_a = 0.01
        self.acc = 0.0      # decaying signal accumulator
        self.decay = 0.6
        self.last_pos = None
        self.idle = 0
        self.flip = 1

    def _valid(self, x):
        try:
            return x is not None and math.isfinite(float(x)) and float(x) > 0
        except Exception:
            return False

    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        pos = int(obs.get("position", 0) or 0)
        if self.last_pos is None or pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        mid = obs.get("mid")
        if not self._valid(mid):
            tp = obs.get("trade_prices") or []
            if tp and self._valid(tp[-1]):
                mid = float(tp[-1])
            elif self.mids:
                mid = self.mids[-1]
            else:
                return []
        mid = float(mid)

        floor_vol = max(self.tick * 0.5, mid * 2e-5)
        if self.mids:
            d1 = mid - self.mids[-1]
            a = abs(d1)
            if self.sv is None:
                self.sv = max(a, floor_vol)
                self.lv = max(a, floor_vol)
            else:
                self.sv += self.sv_a * (a - self.sv)
                self.lv += self.lv_a * (a - self.lv)
        self.mids.append(mid)
        if len(self.mids) > self.keep:
            self.mids.pop(0)

        sig = 0.0
        if self.sv is not None and len(self.mids) >= 4:
            lv = max(self.lv, floor_vol)
            sv = max(self.sv, floor_vol)
            r1 = self.mids[-1] - self.mids[-2]
            r3 = self.mids[-1] - self.mids[-4]
            move = (0.6 * r1 + 0.4 * r3 / math.sqrt(3.0)) / lv
            move = max(-3.0, min(3.0, move))
            ratio = sv / lv
            # regime weight: +1 follow when vol expanding, -1 fade when compressed
            w = math.tanh(2.5 * (ratio - 1.15))
            sig = w * move

        self.acc = self.decay * self.acc + sig
        target = int(round(self.max_pos * math.tanh(0.35 * self.acc)))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        # keep active without reacting to price levels: small alternating nudge
        if diff == 0 and self.idle >= 2:
            if abs(pos) >= self.max_pos - 3:
                diff = -3 if pos > 0 else 3
            else:
                diff = 3 * self.flip
                self.flip = -self.flip

        diff = max(-self.max_pos - pos, min(self.max_pos - pos, diff))
        if diff == 0:
            return []

        side = "buy" if diff > 0 else "sell"
        qty_total = abs(diff)

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        book_ok = self._valid(bb) and self._valid(ba) and float(ba) > float(bb)

        use_market = (not book_ok) or qty_total >= 15 or self.idle >= 3

        orders = []
        if use_market:
            remaining = qty_total
            while remaining > 0 and len(orders) < self.max_orders:
                q = min(self.max_qty, remaining)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                remaining -= q
        else:
            bb = float(bb)
            ba = float(ba)
            # join the touch on our side; aggressive part crosses at the opposite touch
            passive_px = self._rt(bb if side == "buy" else ba)
            cross_px = self._rt(ba if side == "buy" else bb)
            n_cross = qty_total // 2 if qty_total >= 6 else 0
            remaining = n_cross
            while remaining > 0 and len(orders) < self.max_orders:
                q = min(self.max_qty, remaining)
                orders.append({"side": side, "type": "limit", "price": cross_px, "qty": int(q)})
                remaining -= q
            remaining = qty_total - n_cross
            while remaining > 0 and len(orders) < self.max_orders:
                q = min(self.max_qty, remaining)
                orders.append({"side": side, "type": "limit", "price": passive_px, "qty": int(q)})
                remaining -= q

        return orders
