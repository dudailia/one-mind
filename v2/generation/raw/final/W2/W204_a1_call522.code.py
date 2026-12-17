# Strategy: Medium-horizon contrarian that fades the price's deviation from a slow (~150-step) anchor tracking the exchange reference price, sizing its target inventory by a volatility-normalised z-score that is amplified near the 5% price band, and stepping toward that target with crossing or one-tick-improved limit orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        # slow anchor approximating the exchange reference price (~300-step trade average)
        self.anchor = None
        self.alpha = 1.0 - math.exp(math.log(0.5) / 150.0)
        self.devs = []
        self.dev_window = 300
        self.mids = []
        self.idle = 0
        self.last_pos = None

    def _clip_qty(self, q):
        return int(max(0, min(self.max_qty, q)))

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(obs.get("best_ask", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        if mid <= 0 or not math.isfinite(mid):
            return []
        if bb <= 0 or ba <= 0 or ba <= bb:
            bb = mid - self.tick
            ba = mid + self.tick

        # track idleness
        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        # anchor: blend of slow EMA of mid and observed trade prices
        tp = obs.get("trade_prices") or []
        px = mid
        if len(tp) > 0:
            arr = np.asarray(tp, dtype=float)
            arr = arr[np.isfinite(arr)]
            if arr.size > 0:
                px = 0.5 * mid + 0.5 * float(arr.mean())
        if self.anchor is None:
            self.anchor = px
        else:
            self.anchor += self.alpha * (px - self.anchor)

        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids.pop(0)

        dev = mid - self.anchor
        self.devs.append(dev)
        if len(self.devs) > self.dev_window:
            self.devs.pop(0)

        # volatility normalisation
        if len(self.devs) >= 30:
            sd = float(np.std(np.asarray(self.devs)))
        else:
            if len(self.mids) >= 3:
                d = np.diff(np.asarray(self.mids))
                sd = float(np.std(d)) * math.sqrt(30.0)
            else:
                sd = 0.0
        sd = max(sd, 2.0 * self.tick, mid * 0.0005)
        z = dev / sd

        # band proximity: deviation as fraction of the 5% band
        band_frac = abs(dev) / max(1e-9, 0.05 * self.anchor)
        amp = 1.0 + 1.5 * min(1.0, band_frac) ** 2

        raw = -math.tanh(z * amp / 1.6)
        target = int(round(raw * self.max_pos))
        target = max(-self.max_pos, min(self.max_pos, target))

        gap = target - pos
        orders = []

        # keep active: if idle a while, nudge toward target or pulse 1-2 shares toward z-implied side
        if gap == 0 and self.idle >= 2:
            nudge = -1 if z > 0 else 1
            if abs(pos + nudge) <= self.max_pos:
                gap = nudge * 2
            else:
                gap = -nudge * 2

        if gap == 0:
            return []

        side = "buy" if gap > 0 else "sell"
        absgap = abs(gap)
        spread = ba - bb

        if absgap >= 3 or self.idle >= 3:
            # aggressive: crossing limit at opposite touch, plus one tick of slack
            remaining = absgap
            n = 0
            while remaining > 0 and n < min(3, self.max_orders):
                q = self._clip_qty(remaining)
                if q <= 0:
                    break
                if side == "buy":
                    price = round(ba + self.tick * n, 2)
                else:
                    price = round(bb - self.tick * n, 2)
                orders.append({"side": side, "type": "limit", "price": price, "qty": q})
                remaining -= q
                n += 1
        else:
            q = self._clip_qty(absgap)
            if spread > 1.5 * self.tick:
                price = bb + self.tick if side == "buy" else ba - self.tick
            else:
                price = bb if side == "buy" else ba
            orders.append({"side": side, "type": "limit", "price": round(price, 2), "qty": q})

        return orders
