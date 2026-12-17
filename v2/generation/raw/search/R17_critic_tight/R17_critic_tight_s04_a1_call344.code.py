# Strategy: Medium-horizon trend follower that sizes its position from a Donchian-channel location plus a regression-slope t-statistic of log mid price over 30-60 steps, scales down near the exchange price band, and trades toward the target with marketable orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.hist_cap = 400
        self.N = 60          # channel window
        self.M = 30          # regression window
        self.ref = None      # estimate of exchange reference price
        self.last_pos = 0
        self.idle = 0
        self.parity = 1

    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _signal(self):
        n = len(self.mids)
        if n < 12:
            return 0.0
        arr = np.asarray(self.mids, dtype=float)
        # Channel location
        w = arr[-min(n, self.N):]
        hi = float(np.max(w))
        lo = float(np.min(w))
        rng = hi - lo
        if rng > 1e-12:
            chan = 2.0 * (arr[-1] - lo) / rng - 1.0
        else:
            chan = 0.0
        # Regression slope t-stat on log price
        y = np.log(arr[-min(n, self.M):])
        m = len(y)
        x = np.arange(m, dtype=float)
        xc = x - x.mean()
        sxx = float(np.sum(xc * xc))
        if sxx <= 0:
            return 0.0
        yc = y - y.mean()
        slope = float(np.sum(xc * yc)) / sxx
        resid = yc - slope * xc
        dof = max(m - 2, 1)
        sig = math.sqrt(float(np.sum(resid * resid)) / dof)
        if sig < 1e-12:
            t = 0.0 if abs(slope) < 1e-15 else math.copysign(5.0, slope)
        else:
            t = slope / (sig / math.sqrt(sxx))
        s = 0.5 * chan + 0.5 * math.tanh(t / 2.5)
        if not math.isfinite(s):
            return 0.0
        return max(-1.0, min(1.0, s))

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")
        ok_bb = bb is not None and math.isfinite(bb) and bb > 0
        ok_ba = ba is not None and math.isfinite(ba) and ba > 0
        if mid is None or not math.isfinite(mid) or mid <= 0:
            if ok_bb and ok_ba:
                mid = 0.5 * (bb + ba)
            elif self.mids:
                mid = self.mids[-1]
            else:
                return []
        if not ok_bb:
            bb = mid - self.tick
        if not ok_ba:
            ba = mid + self.tick
        if ba <= bb:
            ba = bb + self.tick

        self.mids.append(float(mid))
        if len(self.mids) > self.hist_cap:
            del self.mids[: len(self.mids) - self.hist_cap]

        tp = obs.get("trade_prices") or []
        px = float(np.mean(tp[-10:])) if len(tp) > 0 else float(mid)
        if not math.isfinite(px) or px <= 0:
            px = float(mid)
        if self.ref is None:
            self.ref = px
        else:
            self.ref += (px - self.ref) / 300.0

        pos = int(obs.get("position", 0))
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        signal = self._signal()
        target = int(round(signal * 0.9 * self.maxp))

        # Price-band awareness: don't push further into the band edge
        dev = (mid - self.ref) / self.ref if self.ref > 0 else 0.0
        if dev > 0.035 and target > 0:
            target = int(target * max(0.0, (0.05 - dev) / 0.015))
        elif dev < -0.035 and target < 0:
            target = int(target * max(0.0, (0.05 + dev) / 0.015))
        target = max(-self.maxp, min(self.maxp, target))

        diff = target - pos

        # Keep active: if idle and near target, nudge along trend (or reverse at the limit)
        if self.idle >= 2 and abs(diff) < 2:
            if signal > 0:
                d = 1
            elif signal < 0:
                d = -1
            else:
                self.parity = -self.parity
                d = self.parity
            if abs(pos + 3 * d) > self.maxp:
                d = -d
            diff = 3 * d

        orders = []
        if abs(diff) >= 2:
            side = "buy" if diff > 0 else "sell"
            q = min(abs(diff), self.maxq)
            if abs(diff) >= 6 or self.idle >= 2:
                orders.append({"side": side, "type": "market", "qty": int(q)})
            else:
                price = self._rt(ba) if side == "buy" else self._rt(bb)
                orders.append({"side": side, "type": "limit", "price": price, "qty": int(q)})
            rem = abs(diff) - q
            if rem > 0 and len(orders) < self.maxo:
                price = self._rt(bb) if side == "buy" else self._rt(ba)
                orders.append({"side": side, "type": "limit", "price": price,
                               "qty": int(min(rem, self.maxq))})
        else:
            # Near target: rest a small passive order leaning with the trend
            if signal > 0.05 and pos + 2 <= self.maxp:
                orders.append({"side": "buy", "type": "limit", "price": self._rt(bb), "qty": 2})
            elif signal < -0.05 and pos - 2 >= -self.maxp:
                orders.append({"side": "sell", "type": "limit", "price": self._rt(ba), "qty": 2})

        return orders[: self.maxo]
