# Strategy: Absorption trader that fades signed order flow which fails to move the price (hidden liquidity absorbing aggressors), confirmed by deep-book (levels 2-5) depth asymmetry, and executes with a mix of passive joins and market orders while forcing regular inventory turnover.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.window = 20
        self.last_pos = 0
        self.idle = 0
        self.sig_ema = 0.0
        self.mids = []

    def _absorption_signal(self, prices, vols):
        n = min(len(prices), len(vols))
        if n < 6:
            return 0.0
        w = min(self.window, n)
        p = np.asarray(prices[-w:], dtype=float)
        v = np.asarray(vols[-w:], dtype=float)
        gross = float(np.sum(np.abs(v)))
        if gross <= 0:
            return 0.0
        flow = float(np.sum(v)) / gross  # in [-1, 1]
        diffs = np.diff(np.asarray(prices[-n:], dtype=float))
        vol = float(np.std(diffs)) if diffs.size > 1 else 0.0
        vol = max(vol, self.tick)
        dp = (p[-1] - p[0]) / (vol * math.sqrt(w))
        expected = math.tanh(dp)  # price-implied flow direction
        # Flow not rewarded by price = absorbed by hidden opposite interest -> fade it.
        unrewarded = flow - expected
        return -math.tanh(1.5 * unrewarded)

    def _deep_depth_signal(self, bids, asks):
        db = sum(q for _, q in bids[1:5]) if len(bids) > 1 else 0.0
        da = sum(q for _, q in asks[1:5]) if len(asks) > 1 else 0.0
        tot = db + da
        if tot <= 0:
            return 0.0
        return (db - da) / tot

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        pos = int(obs.get("position", 0))
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)
        mid = float(obs.get("mid", 0.0) or 0.0)

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        if mid <= 0 or best_bid <= 0 or best_ask <= 0 or best_ask <= best_bid:
            return []

        a = self._absorption_signal(obs.get("trade_prices", []) or [],
                                    obs.get("trade_volumes", []) or [])
        d = self._deep_depth_signal(bids, asks)
        raw = 0.65 * a + 0.35 * d
        self.sig_ema = 0.6 * self.sig_ema + 0.4 * raw
        s = max(-1.0, min(1.0, 1.4 * self.sig_ema))

        target = int(round(s * self.max_pos))
        # Hysteresis band to avoid jitter on tiny signals.
        if abs(s) < 0.1:
            target = int(round(pos * 0.7))
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        # Force turnover if idle: nudge inventory in the signal direction, or toward flat.
        if diff == 0 and self.idle >= 1:
            if abs(pos) >= self.max_pos - 2 or s == 0:
                diff = -int(np.sign(pos)) * 3 if pos != 0 else (3 if np.random.rand() < 0.5 else -3)
            else:
                diff = 3 if s >= 0 else -3

        orders = []
        if diff == 0:
            return orders

        side = "buy" if diff > 0 else "sell"
        qty_total = abs(diff)
        urgent = qty_total >= 15 or self.idle >= 2

        if urgent:
            q = min(qty_total, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            qty_total -= q
            # Rest of the move goes passive at the touch.
            if qty_total > 0:
                q2 = min(qty_total, self.max_qty)
                px = best_bid if side == "buy" else best_ask
                orders.append({"side": side, "type": "limit",
                               "price": round(px, 2), "qty": int(q2)})
        else:
            spread = best_ask - best_bid
            if side == "buy":
                px = best_bid + self.tick if spread > 2 * self.tick else best_bid
            else:
                px = best_ask - self.tick if spread > 2 * self.tick else best_ask
            remaining = qty_total
            while remaining > 0 and len(orders) < min(3, self.max_orders):
                q = min(remaining, self.max_qty)
                orders.append({"side": side, "type": "limit",
                               "price": round(px, 2), "qty": int(q)})
                remaining -= q
                px = px - self.tick if side == "buy" else px + self.tick

        return orders[: self.max_orders]
