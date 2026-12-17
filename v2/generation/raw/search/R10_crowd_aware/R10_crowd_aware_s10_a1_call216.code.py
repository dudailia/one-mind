# Strategy: Absorption trader that fades aggressive trade flow which fails to move the price (passive walls soaking up buyers or sellers), adds a resting-depth tilt and a fade near the exchange price band, and trades toward the resulting target with marketable and passive orders plus a small anti-idle nudge.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.last_pos = None
        self.idle = 0
        self.sig_ema = 0.0
        self.mids = []
        self.flip = 1
        self.step_count = 0

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _signal(self, obs, mid):
        sig = 0.0
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        n = min(len(tp), len(tv), 30)
        if n >= 8:
            p = np.asarray(tp[-n:], dtype=float)
            v = np.asarray(tv[-n:], dtype=float)
            p = np.where(p > 0, p, mid)
            gross = float(np.sum(np.abs(v)))
            if gross > 0:
                flow = float(np.sum(v)) / gross
                lp = np.log(p)
                r = np.diff(lp)
                vol = float(np.std(r)) + 1e-6
                move = (lp[-1] - lp[0]) / (vol * math.sqrt(max(n - 1, 1)))
                # Absorption: flow that is not matched by a price move.
                absorb = flow - 0.6 * math.tanh(move)
                sig -= 1.2 * absorb

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        B = float(sum(q for _, q in bids[:5])) if bids else 0.0
        A = float(sum(q for _, q in asks[:5])) if asks else 0.0
        if B + A > 0:
            sig += 0.35 * (B - A) / (B + A)

        # Price band awareness: fade when far from the estimated reference.
        if len(self.mids) >= 50:
            ref = float(np.mean(self.mids))
            if ref > 0:
                dev = (mid - ref) / ref
                ad = abs(dev)
                if ad > 0.03:
                    sig -= math.copysign(min((ad - 0.03) / 0.015, 1.5), dev)
        return sig

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        self.step_count += 1
        pos = int(obs.get("position", 0))
        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        mid = float(obs.get("mid") or 0.0)
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not mid or mid <= 0:
            if bb and ba:
                mid = 0.5 * (float(bb) + float(ba))
            else:
                return []
        bb = float(bb) if bb else mid - self.tick
        ba = float(ba) if ba else mid + self.tick
        if ba <= bb:
            ba = bb + self.tick

        self.mids.append(mid)
        if len(self.mids) > 300:
            self.mids.pop(0)

        sig = self._signal(obs, mid)
        self.sig_ema = 0.7 * self.sig_ema + 0.3 * sig
        target = int(round(self.maxp * math.tanh(1.5 * self.sig_ema)))
        if self.step_count % 5 == 0:
            self.flip = -self.flip
        if self.idle >= 2:
            target += 6 * self.flip
        target = max(-self.maxp, min(self.maxp, target))

        diff = target - pos
        orders = []
        spread = ba - bb
        aggressive = False

        if abs(diff) >= 3:
            q = min(self.maxq, abs(diff))
            if diff > 0:
                orders.append({"side": "buy", "type": "limit", "price": self._rp(ba), "qty": q})
            else:
                orders.append({"side": "sell", "type": "limit", "price": self._rp(bb), "qty": q})
            aggressive = True
            rem = abs(diff) - q
            if rem > 0:
                q2 = min(self.maxq, rem)
                if diff > 0:
                    orders.append({"side": "buy", "type": "limit", "price": self._rp(bb), "qty": q2})
                else:
                    orders.append({"side": "sell", "type": "limit", "price": self._rp(ba), "qty": q2})
        elif abs(diff) > 0:
            improve = self.tick if spread > 1.5 * self.tick else 0.0
            if diff > 0:
                orders.append({"side": "buy", "type": "limit", "price": self._rp(bb + improve), "qty": abs(diff)})
            else:
                orders.append({"side": "sell", "type": "limit", "price": self._rp(ba - improve), "qty": abs(diff)})

        if self.idle >= 2 and not aggressive:
            d = diff if diff != 0 else self.flip
            if d > 0 and pos + 2 <= self.maxp:
                orders.append({"side": "buy", "type": "limit", "price": self._rp(ba), "qty": 2})
            elif d < 0 and pos - 2 >= -self.maxp:
                orders.append({"side": "sell", "type": "limit", "price": self._rp(bb), "qty": 2})
            elif pos > 0:
                orders.append({"side": "sell", "type": "limit", "price": self._rp(bb), "qty": 2})
            else:
                orders.append({"side": "buy", "type": "limit", "price": self._rp(ba), "qty": 2})

        out = []
        for o in orders[: self.maxo]:
            q = int(min(self.maxq, max(0, o["qty"])))
            if q <= 0 or o["price"] <= 0:
                continue
            o["qty"] = q
            out.append(o)
        return out
