# Strategy: Fades trade-tape exhaustion, meaning signed trade flow combined with the last trade's deviation from the tape VWAP over the last 50 trades, holding contrarian positions for roughly 15-40 steps and resizing smoothly toward a target opposite to recent aggressive buying or selling.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.sig = 0.0
        self.alpha = 0.07          # ~10-step half-life smoothing -> 15-40 step holds
        self.gain = 1.3
        self.last_mid = None

    def _tape_signal(self, obs):
        prices = obs.get("trade_prices") or []
        vols = obs.get("trade_volumes") or []
        n = min(len(prices), len(vols))
        if n < 8:
            return None
        p = np.asarray(prices[-n:], dtype=float)
        v = np.asarray(vols[-n:], dtype=float)
        av = np.abs(v)
        tot = av.sum()
        if tot <= 0:
            return None
        vwap = float((p * av).sum() / tot)
        sd = float(p.std())
        sd = max(sd, self.tick)
        # recent price relative to tape VWAP (use the last few trades, volume-weighted)
        k = min(5, n)
        rv = av[-k:]
        rp = float((p[-k:] * rv).sum() / rv.sum()) if rv.sum() > 0 else float(p[-1])
        dev_z = (rp - vwap) / sd
        # signed flow imbalance, recency-weighted
        w = np.linspace(0.5, 1.5, n)
        flow = float((v * w).sum() / max((av * w).sum(), 1e-9))
        return 0.55 * max(-3.0, min(3.0, dev_z)) / 1.5 + 0.45 * flow

    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            best_bid = float(obs.get("best_bid", 0.0) or 0.0)
            best_ask = float(obs.get("best_ask", 0.0) or 0.0)
            mid = float(obs.get("mid", 0.0) or 0.0)
            pos = int(obs.get("position", 0) or 0)
            if mid <= 0 or best_bid <= 0 or best_ask <= 0 or best_ask < best_bid:
                return orders

            raw = self._tape_signal(obs)
            if raw is None:
                raw = 0.0
            # also add a small term for the most recent mid move against the tape
            # (keeps the signal responsive between trade bursts)
            if self.last_mid is not None:
                mv = (mid - self.last_mid) / max(mid * 0.001, self.tick)
                raw += 0.1 * max(-2.0, min(2.0, mv))
            self.last_mid = mid

            self.sig = (1.0 - self.alpha) * self.sig + self.alpha * raw
            # fade: target opposes exhaustion
            target = -self.max_pos * math.tanh(self.gain * self.sig * 2.0)
            target = int(round(max(-self.max_pos, min(self.max_pos, target))))

            delta = target - pos
            if delta == 0:
                return orders

            spread = best_ask - best_bid
            qty_left = min(abs(delta), self.max_qty * 2)
            side = "buy" if delta > 0 else "sell"
            n_orders = 0
            while qty_left > 0 and n_orders < min(2, self.max_orders):
                q = min(self.max_qty, qty_left)
                if spread <= 3 * self.tick + 1e-9 or abs(delta) > 25:
                    # cross the spread with a marketable limit at the touch
                    price = best_ask if side == "buy" else best_bid
                else:
                    # wide spread: improve inside the spread instead of crossing
                    price = (best_bid + self.tick) if side == "buy" else (best_ask - self.tick)
                price = round(round(price / self.tick) * self.tick, 2)
                orders.append({"side": side, "type": "limit", "price": price, "qty": int(q)})
                qty_left -= q
                n_orders += 1
        except Exception:
            return []
        return orders
