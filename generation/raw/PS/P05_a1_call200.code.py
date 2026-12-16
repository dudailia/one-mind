import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = params.get("tick_size", 0.01)
        self.max_pos = params.get("max_position", 100)
        self.max_qty = params.get("max_order_qty", 10)
        self.max_orders = params.get("max_orders_per_tick", 10)
        self.entry_price = None
        self.peak = None
        self.last_add_price = None

    def _tape(self, obs):
        p = obs.get("trade_prices", []) or []
        v = obs.get("trade_volumes", []) or []
        n = min(len(p), len(v))
        if n < 6:
            return 0.0, 0.0, 0.0
        p = np.array(p[-n:], dtype=float)
        v = np.array(v[-n:], dtype=float)
        k = min(10, n)
        recent_vol = np.abs(v[-k:]).mean()
        base_vol = np.abs(v).mean() + 1e-9
        vol_ratio = recent_vol / base_vol
        trend = p[-1] - p[-k]
        flow = v[-k:].sum() / (np.abs(v[-k:]).sum() + 1e-9)
        return trend, vol_ratio, flow

    def _orders(self, side, qty, typ="market", price=None):
        out = []
        qty = int(qty)
        while qty > 0 and len(out) < self.max_orders:
            q = min(qty, self.max_qty)
            o = {"side": side, "type": typ, "qty": q}
            if typ == "limit":
                o["price"] = round(price, 2)
            out.append(o)
            qty -= q
        return out

    def on_tick(self, obs: dict) -> list:
        try:
            pos = int(obs["position"])
            mid = float(obs["mid"])
            bb = float(obs["best_bid"])
            ba = float(obs["best_ask"])
            if not (mid > 0) or math.isnan(mid):
                return []
            trend, vr, flow = self._tape(obs)
            orders = []

            if pos == 0:
                self.entry_price = None
                self.peak = None
                self.last_add_price = None

            # Track peak for trailing stop (never sell winners early: wide trail)
            if pos > 0:
                self.peak = mid if self.peak is None else max(self.peak, mid)
            elif pos < 0:
                self.peak = mid if self.peak is None else min(self.peak, mid)

            # Tape signal: volume swelling on rising prices -> pool accumulating
            bull = trend > 0 and vr > 1.15 and flow > 0.15
            bear = trend < 0 and vr > 1.5 and flow < -0.4

            # Catastrophic stop only (reckless): big adverse move from average
            if pos > 0 and self.entry_price is not None:
                if mid < self.entry_price * 0.93:
                    return self._orders("sell", min(pos, self.max_qty * self.max_orders))
                # trailing stop wide, only after a good run
                if self.peak > self.entry_price * 1.03 and mid < self.peak * 0.975:
                    return self._orders("sell", min(pos, self.max_qty * self.max_orders))
            if pos < 0 and self.entry_price is not None:
                if mid > self.entry_price * 1.07:
                    return self._orders("buy", min(-pos, self.max_qty * self.max_orders))

            if bull and pos < self.max_pos:
                qty = min(self.max_pos - pos, 20 if vr > 1.5 else 10)
                orders += self._orders("buy", qty, "market")
                if pos <= 0:
                    self.entry_price = ba
                else:
                    tot = pos + qty
                    self.entry_price = (self.entry_price * pos + ba * qty) / tot if self.entry_price else ba
                self.last_add_price = mid
            elif pos > 0 and self.entry_price is not None and mid < self.entry_price * 0.99 \
                    and (self.last_add_price is None or mid < self.last_add_price - 0.03) \
                    and flow > -0.5 and pos < self.max_pos:
                # average down: the tape will come back
                qty = min(self.max_pos - pos, 10)
                orders += self._orders("buy", qty, "market")
                tot = pos + qty
                self.entry_price = (self.entry_price * pos + ba * qty) / tot
                self.last_add_price = mid
            elif bear and pos > -self.max_pos and pos <= 0:
                qty = min(self.max_pos + pos, 5)
                orders += self._orders("sell", qty, "market")
                self.entry_price = bb if pos == 0 else self.entry_price
            elif pos == 0 and trend >= 0:
                # idle: bid passively at the touch to get in on the pool's side
                orders += self._orders("buy", 5, "limit", bb)

            return orders[: self.max_orders]
        except Exception:
            return []
