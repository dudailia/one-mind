# Strategy: Short-horizon jump-attribution trader that classifies each sudden volatility-normalized mid jump as trade-driven (follow it) or quote/cancellation-driven (fade it) based on the aligned signed volume of the newly printed trades and spread widening, then holds a linearly decaying position for 3-8 steps with a volatility stop.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_mid = None
        self.prev_trades = []
        self.vol = None
        self.absvol = 1.0
        self.spread_ema = None
        self.thr = 2.0
        self.active = False
        self.dir = 0
        self.size = 0
        self.entry_step = 0
        self.entry_mid = 0.0
        self.entry_vol = 0.01
        self.hold = 5

    def _new_trades(self, cur):
        prev = self.prev_trades
        n = len(cur)
        if n == 0:
            return []
        if not prev:
            return []
        lp = len(prev)
        for s in range(0, n + 1):
            k = n - s
            if k == 0:
                return cur
            if k > lp:
                continue
            if cur[:k] == prev[lp - k:]:
                return cur[k:]
        return cur

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        mid = obs.get("mid")
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        if mid is None or not (mid > 0) or math.isnan(mid):
            return []
        spread = obs.get("spread")
        if spread is None or not (spread > 0) or math.isnan(spread):
            spread = self.tick
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        m = min(len(tp), len(tv))
        cur = [(float(tp[i]), float(tv[i])) for i in range(len(tp) - m, len(tp))] if m else []
        new = self._new_trades(cur)
        self.prev_trades = cur
        new_signed = sum(v for _, v in new)
        new_abs = sum(abs(v) for _, v in new)

        if self.prev_mid is None:
            self.prev_mid = mid
            self.vol = self.tick
            self.spread_ema = spread
            return []

        d = mid - self.prev_mid
        self.prev_mid = mid
        vol = max(self.vol, 0.5 * self.tick)
        z = d / vol
        self.vol = 0.95 * self.vol + 0.05 * abs(d)
        avg_abs = self.absvol
        self.absvol = 0.95 * self.absvol + 0.05 * new_abs
        sp_ref = self.spread_ema
        self.spread_ema = 0.97 * self.spread_ema + 0.03 * spread

        # ---- event detection and attribution ----
        if abs(z) > self.thr and d != 0:
            sgn = 1 if d > 0 else -1
            aligned = sgn * new_signed / (avg_abs + 1.0)
            wide = spread > 1.5 * sp_ref + 0.5 * self.tick
            mode = None
            if aligned > 0.6 and not wide:
                mode = "follow"
                ndir = sgn
                hold = 7
            elif aligned < 0.15:
                mode = "fade"
                ndir = -sgn
                hold = 4 if not wide else 5
            if mode is not None:
                excess = abs(z) - self.thr
                size = int(35 + 15 * excess + (10 if (mode == "fade" and wide) else 0))
                size = max(25, min(self.max_pos, size))
                self.active = True
                self.dir = ndir
                self.size = size
                self.hold = hold
                self.entry_step = step
                self.entry_mid = mid
                self.entry_vol = vol
                self.thr += 0.12
        self.thr -= 0.012
        self.thr = min(4.0, max(1.0, self.thr))

        # ---- target position ----
        target = 0
        if self.active:
            age = step - self.entry_step
            move = self.dir * (mid - self.entry_mid) / max(self.entry_vol, 0.5 * self.tick)
            if move < -2.5:
                self.active = False
            elif move > 3.0 and self.hold > age + 2:
                self.hold = age + 2
            if self.active:
                if age >= self.hold:
                    self.active = False
                else:
                    frac = 1.0 - age / float(self.hold)
                    target = int(round(self.dir * self.size * frac))
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        if diff == 0:
            return []

        side = "buy" if diff > 0 else "sell"
        qty_total = min(abs(diff), 3 * self.max_qty)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        price = None
        if side == "buy":
            ba = obs.get("best_ask")
            if ba is not None and ba > 0 and asks:
                price = self._round(ba + 2 * self.tick)
        else:
            bb = obs.get("best_bid")
            if bb is not None and bb > 0 and bids:
                price = self._round(max(self.tick, bb - 2 * self.tick))

        orders = []
        n_orders = 0
        while qty_total > 0 and n_orders < self.max_orders:
            q = min(self.max_qty, qty_total)
            if price is not None:
                orders.append({"side": side, "type": "limit", "price": price, "qty": int(q)})
            else:
                orders.append({"side": side, "type": "market", "qty": int(q)})
            qty_total -= q
            n_orders += 1
        return orders
