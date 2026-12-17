# Strategy: Trades against aggressive order flow that fails to move price (absorption), using the divergence between deep-book and top-of-book imbalance plus price-band pressure, and adjusts position every few steps with passive joins and small market probes.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.ref = None
        self.sig = 0.0
        self.last_pos = 0
        self.idle = 0
        self.flip = 1

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _absorption(self, prices, vols):
        n = min(len(prices), len(vols))
        if n < 8:
            return 0.0
        w = min(20, n)
        p = np.asarray(prices[-w:], dtype=float)
        v = np.asarray(vols[-w:], dtype=float)
        gross = float(np.sum(np.abs(v)))
        if gross <= 0:
            return 0.0
        net = float(np.sum(v))
        imb = net / gross
        if abs(imb) < 0.15:
            return 0.0
        allp = np.asarray(prices[-n:], dtype=float)
        d = np.diff(allp)
        sd = float(np.std(d)) if len(d) > 1 else 0.0
        sigma = sd * math.sqrt(w) + 1e-9
        move = float(p[-1] - p[0])
        eff = move * (1.0 if net > 0 else -1.0) / sigma
        # strong flow with little or adverse price response -> absorbed; side with absorber
        absorbed = max(0.0, 1.0 - max(eff, -1.0))
        return -math.copysign(1.0, net) * abs(imb) * min(absorbed, 1.5)

    def _depth_shape(self, bids, asks):
        if not bids or not asks:
            return 0.0
        b1 = float(bids[0][1])
        a1 = float(asks[0][1])
        top = (b1 - a1) / (b1 + a1) if (b1 + a1) > 0 else 0.0
        bd = sum(float(q) for _, q in bids[1:5])
        ad = sum(float(q) for _, q in asks[1:5])
        deep = (bd - ad) / (bd + ad) if (bd + ad) > 0 else 0.0
        return deep - 0.5 * top

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        prices = obs.get("trade_prices") or []
        vols = obs.get("trade_volumes") or []

        if not (mid > 0) or bb is None or ba is None:
            return []
        bb = float(bb)
        ba = float(ba)
        if not (bb > 0 and ba > 0 and ba >= bb):
            return []

        # idle tracking
        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        # reference price proxy (slow EMA of last trade / mid)
        px = float(prices[-1]) if prices else mid
        if self.ref is None:
            self.ref = px
        else:
            self.ref += (px - self.ref) * (2.0 / 301.0)

        a = self._absorption(prices, vols)
        d = self._depth_shape(bids, asks)

        dev = (mid - self.ref) / self.ref if self.ref > 0 else 0.0
        band = 0.0
        if abs(dev) > 0.03:
            band = -math.copysign(min((abs(dev) - 0.03) / 0.02, 1.0), dev)

        raw = 0.55 * a + 0.35 * d + 0.5 * band
        self.sig += 0.35 * (raw - self.sig)

        target = int(round(math.tanh(2.0 * self.sig) * self.max_pos * 0.8))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        orders = []
        spread = ba - bb

        if abs(diff) >= 15:
            q = min(self.max_qty, abs(diff) // 2)
            side = "buy" if diff > 0 else "sell"
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": int(q)})
            rest = min(self.max_qty, abs(diff) - q)
            if rest > 0:
                price = bb if diff > 0 else ba
                orders.append({"side": side, "type": "limit",
                               "price": self._rp(price), "qty": int(rest)})
        elif diff != 0:
            side = "buy" if diff > 0 else "sell"
            q = min(self.max_qty, abs(diff))
            # passive join; step inside if spread is wide
            if diff > 0:
                price = bb + self.tick if spread > 2.5 * self.tick else bb
            else:
                price = ba - self.tick if spread > 2.5 * self.tick else ba
            orders.append({"side": side, "type": "limit",
                           "price": self._rp(price), "qty": int(q)})
            if self.idle >= 2:
                orders.append({"side": side, "type": "market",
                               "qty": int(min(3, q))})
        else:
            # at target: keep a small two-tier inventory oscillation around it
            if self.idle >= 2:
                lean = 1 if self.sig >= 0 else -1
                step = self.flip * lean
                self.flip = -self.flip
                if step > 0 and pos < self.max_pos:
                    orders.append({"side": "buy", "type": "market", "qty": 2})
                elif step < 0 and pos > -self.max_pos:
                    orders.append({"side": "sell", "type": "market", "qty": 2})
                elif pos < self.max_pos:
                    orders.append({"side": "buy", "type": "market", "qty": 2})
                else:
                    orders.append({"side": "sell", "type": "market", "qty": 2})
            else:
                # passive one-sided quote leaning with the signal
                if self.sig >= 0 and pos < self.max_pos:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._rp(bb), "qty": 2})
                elif pos > -self.max_pos:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._rp(ba), "qty": 2})

        # enforce limits locally
        clean = []
        proj = pos
        for o in orders[: self.max_orders]:
            q = int(o["qty"])
            if o["side"] == "buy":
                q = min(q, self.max_pos - proj)
            else:
                q = min(q, self.max_pos + proj)
            q = min(q, self.max_qty)
            if q <= 0:
                continue
            o["qty"] = int(q)
            if o["type"] == "limit" and not (o["price"] > 0):
                continue
            clean.append(o)
            if o["type"] == "market":
                proj += q if o["side"] == "buy" else -q
        return clean
