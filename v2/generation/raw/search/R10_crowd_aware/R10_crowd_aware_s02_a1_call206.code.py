# Strategy: Fades order flow that is being absorbed: when signed volume over recent trades is heavy but price has moved less than that flow normally implies, it assumes a hidden passive counterparty and positions against the flow, independent of the direction of recent returns.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.exy = 0.0
        self.exx = 1.0
        self.tgt = 0.0
        self.vol_ref = None
        self.last_pos = None
        self.idle = 0
        self.cap = int(0.85 * self.max_pos)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _run(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0))
        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        mid = float(obs.get("mid", 0.0) or 0.0)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = float(bids[0][0]) if bids else float(obs.get("best_bid", mid) or mid)
        ba = float(asks[0][0]) if asks else float(obs.get("best_ask", mid) or mid)
        if not (bb > 0 and ba > 0) or ba < bb:
            bb, ba = mid - tick, mid + tick
        if mid <= 0:
            mid = 0.5 * (bb + ba)
        spread = ba - bb

        tp = np.asarray(obs.get("trade_prices") or [], dtype=float)
        tv = np.asarray(obs.get("trade_volumes") or [], dtype=float)
        n = min(len(tp), len(tv))
        raw = 0.0
        scale = 1.0
        if n >= 12:
            tp = tp[-n:]
            tv = tv[-n:]
            W = min(20, n - 1)
            F = float(tv[-W:].sum())
            dP = float(tp[-1] - tp[-W - 1])
            mav = float(np.mean(np.abs(tv))) + 1e-9
            d = np.diff(tp)
            sd = float(np.std(d)) + tick * 0.1
            fz = F / (mav * math.sqrt(W))
            pz = dP / (sd * math.sqrt(W))
            if math.isfinite(fz) and math.isfinite(pz):
                # learn how much price normally responds to flow
                self.exy = 0.97 * self.exy + 0.03 * fz * pz
                self.exx = 0.97 * self.exx + 0.03 * fz * fz
                rho = min(2.0, max(0.05, self.exy / (self.exx + 1e-9)))
                s = 1.0 if fz >= 0 else -1.0
                expected = max(0.3, rho * abs(fz))
                unrealized = 1.0 - (pz * s) / expected
                unrealized = min(2.0, max(0.0, unrealized))
                absorption = fz * unrealized
                raw = -math.tanh(absorption / 1.5)
                if self.vol_ref is None:
                    self.vol_ref = sd
                else:
                    self.vol_ref = 0.995 * self.vol_ref + 0.005 * sd
                scale = min(1.0, max(0.4, self.vol_ref / sd))

        inst = raw * self.cap * scale
        self.tgt = 0.7 * self.tgt + 0.3 * inst
        target = int(round(max(-self.cap, min(self.cap, self.tgt))))
        gap = target - pos

        orders = []
        remaining = gap

        # idle guard: never sit still for long
        if self.idle >= 2:
            if gap != 0:
                dirn = 1 if gap > 0 else -1
                q = min(max(1, abs(gap)), 3)
            elif pos != 0:
                dirn = -1 if pos > 0 else 1
                q = min(abs(pos), 2)
            else:
                dirn = 1 if np.random.rand() < 0.5 else -1
                q = 2
            q = min(q, self.max_qty)
            if q > 0:
                orders.append({"side": "buy" if dirn > 0 else "sell",
                               "type": "market", "qty": int(q)})
                remaining -= dirn * q

        if abs(remaining) >= 6:
            q = min(abs(remaining), self.max_qty)
            orders.append({"side": "buy" if remaining > 0 else "sell",
                           "type": "market", "qty": int(q)})
            remaining -= q if remaining > 0 else -q

        if remaining != 0 and len(orders) < self.max_orders:
            q = min(abs(remaining), self.max_qty)
            if remaining > 0:
                px = bb + tick if spread > 2.5 * tick else bb
                px = min(px, ba - tick) if spread > 1.5 * tick else bb
                orders.append({"side": "buy", "type": "limit",
                               "price": self._rp(px), "qty": int(q)})
            else:
                px = ba - tick if spread > 2.5 * tick else ba
                px = max(px, bb + tick) if spread > 1.5 * tick else ba
                orders.append({"side": "sell", "type": "limit",
                               "price": self._rp(px), "qty": int(q)})

        return orders[: self.max_orders]
