# Strategy: Absorption fade that sells into buyer flow which fails to lift price (and buys into seller flow that fails to depress it), inferring hidden passive liquidity from the gap between signed trade flow and realized price impact, executed one-sidedly with an inventory dither to stay active.
import math
import numpy as np


class Strategy:
    def init_state(self):
        self.prev_p = []
        self.prev_v = []
        self.mids = []
        self.flows = []
        self.absflows = []
        self.sig = 0.0
        self.last_pos = 0
        self.idle = 0
        self.dither = 1

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.W = 15
        self.hist = 400
        self.init_state()

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _new_trades(self, prices, vols):
        P = [float(x) for x in prices]
        V = [float(x) for x in vols]
        n0 = len(self.prev_p)
        new = V
        for m in range(n0 + 1):
            k = n0 - m
            if k <= len(P) and P[:k] == self.prev_p[m:] and V[:k] == self.prev_v[m:]:
                new = V[k:]
                break
        self.prev_p = P
        self.prev_v = V
        return new

    def _order(self, side, qty, price, pos):
        if side == "buy":
            qty = min(qty, self.maxp - pos, self.maxq)
        else:
            qty = min(qty, self.maxp + pos, self.maxq)
        qty = int(qty)
        if qty <= 0:
            return None
        return {"side": side, "type": "limit", "price": self._rp(price), "qty": qty}

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0))
        mid = float(obs.get("mid", 0.0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(obs.get("best_ask", 0.0) or 0.0)
        if not (bb > 0 and math.isfinite(bb)):
            bb = mid - tick
        if not (ba > 0 and math.isfinite(ba)):
            ba = mid + tick
        if not (mid > 0 and math.isfinite(mid)):
            mid = 0.5 * (bb + ba)
        if mid <= 0:
            return []

        # activity bookkeeping
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # per-step flow reconstruction
        new = self._new_trades(obs.get("trade_prices") or [], obs.get("trade_volumes") or [])
        self.mids.append(mid)
        self.flows.append(float(sum(new)))
        self.absflows.append(float(sum(abs(x) for x in new)))
        if len(self.mids) > self.hist:
            self.mids = self.mids[-self.hist:]
            self.flows = self.flows[-self.hist:]
            self.absflows = self.absflows[-self.hist:]

        W = self.W
        raw = 0.0
        if len(self.mids) > W + 5:
            F = sum(self.flows[-W:])
            A = sum(self.absflows[-W:])
            f = F / A if A > 0 else 0.0
            d = np.diff(np.asarray(self.mids[-200:], dtype=float))
            sd = float(np.std(d)) if d.size > 1 else 0.0
            sigma = max(sd * math.sqrt(W), tick)
            z = (self.mids[-1] - self.mids[-W - 1]) / sigma
            avgA = float(np.mean(self.absflows[-200:])) * W
            conf = min(1.5, A / (avgA + 1e-9)) if avgA > 0 else 0.0
            sf = 1.0 if f > 0 else (-1.0 if f < 0 else 0.0)
            resp = max(-1.5, min(1.5, z * sf))
            # flow that produced little or adverse price response = absorbed by hidden passive side
            absorb = f * conf * max(0.0, 1.0 - resp) / 2.5
            raw = -absorb
            bq = sum(float(q) for _, q in bids[:5])
            aq = sum(float(q) for _, q in asks[:5])
            if bq + aq > 0:
                D = (bq - aq) / (bq + aq)
                if raw * D > 0:  # visible depth agrees with the absorbing side
                    raw *= 1.3
        self.sig = 0.8 * self.sig + 0.2 * raw

        target = int(round(max(-1.0, min(1.0, self.sig * 3.0)) * self.maxp))
        diff = target - pos
        orders = []

        if abs(diff) >= 3:
            side = "buy" if diff > 0 else "sell"
            q = min(abs(diff), self.maxq)
            px = ba if side == "buy" else bb
            o = self._order(side, q, px, pos)
            if o:
                orders.append(o)
            rem = abs(diff) - q
            if rem > 0 and (ba - bb) > 1.5 * tick:
                ppx = bb + tick if side == "buy" else ba - tick
                exp_pos = pos + (q if side == "buy" else -q)
                o2 = self._order(side, min(rem, self.maxq), ppx, exp_pos)
                if o2:
                    orders.append(o2)
        elif self.idle >= 2:
            if diff != 0:
                side = "buy" if diff > 0 else "sell"
                q = max(2, abs(diff))
            else:
                side = "buy" if self.dither > 0 else "sell"
                self.dither = -self.dither
                q = 2
            if side == "buy" and pos >= self.maxp:
                side = "sell"
            elif side == "sell" and pos <= -self.maxp:
                side = "buy"
            px = ba if side == "buy" else bb
            o = self._order(side, q, px, pos)
            if o:
                orders.append(o)
        else:
            # one-sided passive quote leaning in the signal direction
            if diff != 0:
                side = "buy" if diff > 0 else "sell"
            else:
                side = "buy" if self.sig > 0 else "sell"
            px = bb if side == "buy" else ba
            if (ba - bb) > 1.5 * tick:
                px = px + tick if side == "buy" else px - tick
            o = self._order(side, max(2, abs(diff)), px, pos)
            if o:
                orders.append(o)

        return orders[: self.maxo]
