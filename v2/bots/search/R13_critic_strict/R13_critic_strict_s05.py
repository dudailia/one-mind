# Strategy: Medium-horizon (~80-step) Donchian channel breakout trend follower that goes with price escapes from its recent high/low range (stronger after volatility compression), holds until price retraces to the channel midpoint, removes any exposure to the slow 240-step price-deviation factor by rolling regression, and executes with market orders for large gaps plus passive touch quotes and small forced trades to stay active.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.state = 0
        self.raw_hist = []
        self.z_hist = []
        self.last_pos = None
        self.idle = 0
        self.toggle = 1
        self.chan = 80
        self.last_mid = None

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        pos = int(obs.get("position", 0))
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")
        valid = lambda v: v is not None and isinstance(v, (int, float)) and math.isfinite(v) and v > 0
        if not valid(mid):
            if valid(bb) and valid(ba):
                mid = 0.5 * (bb + ba)
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        mid = float(mid)
        self.last_mid = mid
        if not valid(bb):
            bb = mid - self.tick
        if not valid(ba):
            ba = mid + self.tick
        bb = float(bb)
        ba = float(ba)

        self.mids.append(mid)
        if len(self.mids) > 500:
            self.mids = self.mids[-500:]
        n = len(self.mids)
        arr = np.asarray(self.mids, dtype=float)

        # ---- Donchian channel breakout signal ----
        raw = 0.0
        N = min(self.chan, n - 1)
        if N >= 10:
            window = arr[-N - 1:-1]
            hi = float(window.max())
            lo = float(window.min())
            rng = max(hi - lo, self.tick)
            center = 0.5 * (hi + lo)

            if mid > hi:
                self.state = 1
            elif mid < lo:
                self.state = -1
            elif self.state == 1 and mid < center:
                self.state = 0
            elif self.state == -1 and mid > center:
                self.state = 0

            d = np.diff(arr[-min(n, 61):])
            sig = float(d.std()) if d.size > 3 else 0.0
            if sig > 1e-12:
                comp = rng / (sig * math.sqrt(N))
                strength = min(max(2.0 / max(comp, 0.5), 0.6), 1.4)
            else:
                strength = 1.0

            x = 2.0 * (mid - lo) / rng - 1.0
            x = min(max(x, -1.5), 1.5)
            raw = 0.6 * self.state * strength + 0.5 * x
            raw = min(max(raw, -1.2), 1.2)

        # ---- slow 240-step deviation factor (to be stripped out) ----
        z = 0.0
        if n >= 60:
            w = arr[-240:]
            sd = float(w.std())
            if sd > 1e-12:
                z = (mid - float(w.mean())) / sd
        self.raw_hist.append(raw)
        self.z_hist.append(z)
        if len(self.raw_hist) > 300:
            self.raw_hist = self.raw_hist[-300:]
            self.z_hist = self.z_hist[-300:]

        resid = raw
        if len(self.raw_hist) >= 60:
            r = np.asarray(self.raw_hist[-200:])
            zz = np.asarray(self.z_hist[-200:])
            zc = zz - zz.mean()
            vz = float((zc * zc).mean())
            if vz > 1e-9:
                beta = float((zc * (r - r.mean())).mean()) / vz
                beta = min(max(beta, -2.0), 2.0)
                resid = raw - beta * z

        resid = min(max(resid, -1.0), 1.0)
        target = int(round(resid * self.maxp * 0.9))
        target = max(-self.maxp, min(self.maxp, target))

        # ---- activity tracking ----
        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        orders = []
        diff = target - pos
        bid_px = self._rp(bb)
        ask_px = self._rp(ba)
        if ask_px <= bid_px:
            bid_px = self._rp(mid - self.tick)
            ask_px = self._rp(mid + self.tick)

        traded_market = False
        if abs(diff) >= 3:
            q = min(abs(diff), self.maxq)
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)})
            traded_market = True
        elif self.idle >= 2:
            if diff != 0:
                side = "buy" if diff > 0 else "sell"
            elif pos != 0:
                side = "sell" if pos > 0 else "buy"
            else:
                side = "buy" if self.toggle > 0 else "sell"
                self.toggle = -self.toggle
            orders.append({"side": side, "type": "market", "qty": 1})
            traded_market = True

        # ---- passive touch quotes skewed toward target ----
        rem = diff
        if traded_market and orders:
            o = orders[0]
            rem = diff - (o["qty"] if o["side"] == "buy" else -o["qty"])
        qb = int(min(max(2 + rem, 0), 6))
        qa = int(min(max(2 - rem, 0), 6))
        if pos + qb > self.maxp:
            qb = max(0, self.maxp - pos)
        if pos - qa < -self.maxp:
            qa = max(0, self.maxp + pos)
        if qb > 0 and len(orders) < self.maxo:
            orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": qb})
        if qa > 0 and len(orders) < self.maxo:
            orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": qa})

        return orders[: self.maxo]
