# Strategy: Inventory-skewed passive market maker that quotes around a fair value from book and trade-flow imbalance, with small signal-directed market orders whenever it has gone two steps without a fill.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        try:
            self.dec = max(0, int(round(-math.log10(self.tick))))
        except Exception:
            self.dec = 2
        self.last_pos = 0
        self.idle = 0
        self.last_mid = None
        self.vol = 0.0
        self.flip = 1

    def _down(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, self.dec)

    def _up(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, self.dec)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        t = self.tick
        pos = int(obs.get("position", 0) or 0)

        # activity tracking
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")

        def ok(x):
            return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

        if not ok(mid):
            if ok(bb) and ok(ba):
                mid = 0.5 * (bb + ba)
            elif len(obs.get("trade_prices") or []) > 0:
                mid = float(obs["trade_prices"][-1])
            else:
                return []
        if not ok(bb):
            bb = mid - t
        if not ok(ba):
            ba = mid + t
        if bb >= ba:
            bb, ba = mid - t, mid + t
        spread = max(ba - bb, t)

        # volatility estimate
        if self.last_mid is not None:
            self.vol = 0.95 * self.vol + 0.05 * abs(mid - self.last_mid)
        self.last_mid = mid

        # book imbalance (top 3 levels)
        bv = 0.0
        av = 0.0
        for lvl in bids[:3]:
            try:
                bv += float(lvl[1])
            except Exception:
                pass
        for lvl in asks[:3]:
            try:
                av += float(lvl[1])
            except Exception:
                pass
        imb = (bv - av) / (bv + av) if (bv + av) > 0 else 0.0

        # trade flow imbalance
        tv = obs.get("trade_volumes") or []
        flow = 0.0
        if len(tv) > 0:
            arr = np.asarray(tv[-20:], dtype=float)
            s = np.sum(np.abs(arr))
            if s > 0:
                flow = float(np.sum(arr) / s)

        signal = 0.6 * imb + 0.4 * flow  # in [-1, 1]

        # fair value with inventory skew
        inv = pos / float(self.max_pos)
        risk = spread + 2.0 * self.vol
        fair = mid + 0.35 * signal * spread - 0.8 * inv * risk
        half = max(0.5 * spread * 0.8, t)

        improve = spread > 1.5 * t
        bid_cap = bb + t if improve else bb
        ask_cap = ba - t if improve else ba

        bid_px = min(self._down(fair - half), self._down(bid_cap), self._down(ba - t))
        ask_px = max(self._up(fair + half), self._up(ask_cap), self._up(bb + t))
        if bid_px >= ask_px:
            ask_px = round(bid_px + t, self.dec)

        base = 5.0
        bid_qty = int(round(base * (1.0 - inv) * (1.0 + 0.5 * max(signal, 0.0))))
        ask_qty = int(round(base * (1.0 + inv) * (1.0 + 0.5 * max(-signal, 0.0))))
        bid_qty = max(0, min(self.max_qty, bid_qty, self.max_pos - pos))
        ask_qty = max(0, min(self.max_qty, ask_qty, self.max_pos + pos))

        orders = []

        # hard inventory control
        if abs(pos) > 0.8 * self.max_pos:
            q = min(self.max_qty, 5, abs(pos))
            orders.append({"side": "sell" if pos > 0 else "buy", "type": "market", "qty": int(q)})
            self.idle = 0
        elif self.idle >= 2:
            # keep active: small market order in the most sensible direction
            if abs(pos) > 20:
                side = "sell" if pos > 0 else "buy"
            elif abs(signal) > 0.1:
                side = "buy" if signal > 0 else "sell"
            else:
                side = "buy" if self.flip > 0 else "sell"
                self.flip = -self.flip
            q = 1 if abs(signal) < 0.5 else 2
            if side == "buy":
                q = min(q, self.max_pos - pos)
            else:
                q = min(q, self.max_pos + pos)
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": int(q)})

        if bid_qty > 0 and bid_px > 0:
            orders.append({"side": "buy", "type": "limit", "price": float(bid_px), "qty": int(bid_qty)})
        if ask_qty > 0 and ask_px > 0:
            orders.append({"side": "sell", "type": "limit", "price": float(ask_px), "qty": int(ask_qty)})

        # second, deeper layer to capture larger swings
        deep_b = round(bid_px - 2 * t, self.dec)
        deep_a = round(ask_px + 2 * t, self.dec)
        db = max(0, min(3, self.max_pos - pos - bid_qty))
        da = max(0, min(3, self.max_pos + pos - ask_qty))
        if db > 0 and deep_b > 0 and inv < 0.5:
            orders.append({"side": "buy", "type": "limit", "price": float(deep_b), "qty": int(db)})
        if da > 0 and inv > -0.5:
            orders.append({"side": "sell", "type": "limit", "price": float(deep_a), "qty": int(da)})

        return orders[: self.max_orders]
