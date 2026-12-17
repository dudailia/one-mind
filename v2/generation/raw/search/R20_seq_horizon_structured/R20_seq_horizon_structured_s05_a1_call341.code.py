# Strategy: Fades the part of the recent mid-price move that signed trade flow does not explain (move over the last-50-trade window minus an online-regressed flow-impact estimate), so it bets against flow-unsupported drifts and holds each contrarian view for roughly 10-50 steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # EW regression stats of move (m) on flow (f)
        self.a_stat = 1.0 / 250.0
        self.mm = 0.0
        self.mf = 0.0
        self.vm = 1e-6
        self.vf = 1e-6
        self.cmf = 0.0
        self.vr = 1e-6
        self.n = 0

        # signal smoothing (sets ~10-50 step holding)
        self.a_sig = 0.08
        self.sig = 0.0
        self.gain = 0.55
        self.last_mid = None

    def _clip(self, x, lo, hi):
        return lo if x < lo else (hi if x > hi else x)

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0) or 0.0)
        best_bid = float(obs.get("best_bid", mid) or mid)
        best_ask = float(obs.get("best_ask", mid) or mid)
        pos = int(obs.get("position", 0))
        tp = obs.get("trade_prices", []) or []
        tv = obs.get("trade_volumes", []) or []

        if mid <= 0 or best_ask <= 0 or best_bid <= 0:
            return []

        # Price move over the span of the recent trade buffer, and the signed
        # flow that occurred during that same span.
        if len(tp) >= 2 and len(tv) == len(tp):
            p0 = float(tp[0])
            m = (mid - p0) / mid * 1e4  # bps
            f = float(np.sum(np.asarray(tv, dtype=float)))
            totv = float(np.sum(np.abs(np.asarray(tv, dtype=float)))) + 1e-9
            f = f / math.sqrt(totv)  # scale-robust flow measure
        else:
            m = 0.0
            f = 0.0

        self.n += 1
        a = self.a_stat if self.n > 30 else 1.0 / self.n
        dm = m - self.mm
        df = f - self.mf
        self.mm += a * dm
        self.mf += a * df
        self.vm = (1 - a) * (self.vm + a * dm * dm)
        self.vf = (1 - a) * (self.vf + a * df * df)
        self.cmf = (1 - a) * (self.cmf + a * dm * df)

        beta = self.cmf / (self.vf + 1e-9)
        beta = max(0.0, beta)  # flow impact should not be negative
        resid = (m - self.mm) - beta * (f - self.mf)
        self.vr = (1 - a) * self.vr + a * resid * resid
        z = resid / math.sqrt(self.vr + 1e-9)
        z = self._clip(z, -4.0, 4.0)

        self.sig += self.a_sig * (z - self.sig)

        if self.n < 25:
            return []

        # Fade the flow-unexplained move
        target = -self._clip(self.gain * self.sig, -1.0, 1.0) * self.max_pos
        target = int(round(target))
        target = int(self._clip(target, -self.max_pos, self.max_pos))

        diff = target - pos
        if abs(diff) < 3:
            return []

        orders = []
        remaining = abs(diff)
        side = "buy" if diff > 0 else "sell"
        # Marketable limit at the touch for the bulk; passive limit for the rest
        n_orders = 0
        aggressive_qty = remaining if remaining >= 12 else max(remaining - 4, 0)
        while aggressive_qty > 0 and n_orders < self.max_orders - 1:
            q = min(self.max_qty, aggressive_qty)
            px = best_ask if side == "buy" else best_bid
            orders.append({"side": side, "type": "limit", "price": round(px, 2), "qty": int(q)})
            aggressive_qty -= q
            remaining -= q
            n_orders += 1
            if n_orders >= 2:
                break
        if remaining > 0 and n_orders < self.max_orders:
            q = min(self.max_qty, remaining)
            if side == "buy":
                px = best_bid + self.tick if best_ask - best_bid > 1.5 * self.tick else best_bid
            else:
                px = best_ask - self.tick if best_ask - best_bid > 1.5 * self.tick else best_ask
            orders.append({"side": side, "type": "limit", "price": round(px, 2), "qty": int(q)})

        return orders
