# Strategy: Volume-profile node trader that builds a slowly decaying volume-at-price histogram from newly printed trades, mean-reverts to the local volume-weighted node center when price sits inside a high-volume "accepted" zone, and switches to momentum when price is crossing a thin low-volume gap, working the resulting target with passive and market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.bin_ticks = 2
        self.bin_w = self.tick * self.bin_ticks
        self.window = 25           # bins each side for local node analysis
        self.tau = 1500.0          # decay time constant (steps) of the profile
        self.profile = {}          # bin -> scaled volume
        self.scale = 1.0           # global growth factor for lazy decay
        self.prev_px = []
        self.prev_vol = []
        self.mids = []
        self.last_pos = 0
        self.idle = 0
        self.smooth_target = 0.0

    # ---------- trade bookkeeping ----------
    def _new_trades(self, px, vol):
        n = len(px)
        if n == 0:
            return []
        P = self.prev_px
        V = self.prev_vol
        m = len(P)
        if m == 0:
            return list(zip(px, vol))
        for shift in range(0, n + 1):
            k = n - shift
            if k == 0:
                return list(zip(px, vol))
            if k > m:
                continue
            if px[:k] == P[m - k:] and vol[:k] == V[m - k:]:
                return list(zip(px[k:], vol[k:]))
        return list(zip(px, vol))

    def _add_trades(self, trades, step):
        if not trades:
            return
        w = self.scale
        for p, v in trades:
            b = int(round(p / self.bin_w))
            self.profile[b] = self.profile.get(b, 0.0) + abs(float(v)) * w + 1e-9

    def _advance_decay(self):
        self.scale *= math.exp(1.0 / self.tau)
        if self.scale > 1e6:
            inv = 1.0 / self.scale
            dead = []
            for k in self.profile:
                self.profile[k] *= inv
                if self.profile[k] < 1e-6:
                    dead.append(k)
            for k in dead:
                del self.profile[k]
            self.scale = 1.0

    # ---------- signal ----------
    def _signal(self, mid):
        if not self.profile:
            return 0.0
        cb = int(round(mid / self.bin_w))
        W = self.window
        bins = np.arange(cb - W, cb + W + 1)
        vols = np.array([self.profile.get(int(b), 0.0) for b in bins])
        tot = vols.sum()
        if tot <= 0:
            return 0.0
        prices = bins * self.bin_w
        c = float((vols * prices).sum() / tot)
        var = float((vols * (prices - c) ** 2).sum() / tot)
        sd = max(math.sqrt(max(var, 0.0)), 3 * self.tick)
        z = (mid - c) / sd

        mean_dens = tot / len(vols)
        local = vols[W - 1:W + 2].mean()
        r = local / (mean_dens + 1e-12)

        rev = -max(-2.0, min(2.0, z)) / 2.0

        # direction of travel over last 5 steps
        mom = 0.0
        if len(self.mids) >= 6:
            mv = self.mids[-1] - self.mids[-6]
            mom = max(-1.0, min(1.0, mv / (2 * self.tick + 1e-12) / 3.0))

        a = max(0.0, min(1.0, (0.8 - r) / 0.6))
        sig = (1 - a) * 0.85 * rev + a * 0.7 * mom
        return max(-1.0, min(1.0, sig))

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0))
        bb = float(obs.get("best_bid", mid))
        ba = float(obs.get("best_ask", mid))
        pos = int(obs.get("position", 0))
        px = [float(p) for p in obs.get("trade_prices", [])]
        vol = [float(v) for v in obs.get("trade_volumes", [])]

        if mid <= 0 or not math.isfinite(mid):
            return []

        self._advance_decay()
        self._add_trades(self._new_trades(px, vol), step)
        self.prev_px = px
        self.prev_vol = vol
        self.mids.append(mid)
        if len(self.mids) > 50:
            self.mids = self.mids[-50:]

        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        raw = self._signal(mid) * self.max_pos * 0.8
        self.smooth_target = 0.6 * self.smooth_target + 0.4 * raw
        target = int(round(self.smooth_target))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        orders = []

        def clipq(side, q):
            q = int(min(q, self.max_qty))
            if side == "buy":
                q = min(q, self.max_pos - pos)
            else:
                q = min(q, self.max_pos + pos)
            return max(q, 0)

        if bb <= 0 or ba <= 0 or ba < bb:
            bb = mid - self.tick
            ba = mid + self.tick

        if abs(diff) >= 6:
            side = "buy" if diff > 0 else "sell"
            q = clipq(side, abs(diff))
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": q})
        elif abs(diff) >= 1:
            side = "buy" if diff > 0 else "sell"
            if self.idle >= 2:
                q = clipq(side, min(abs(diff), 3))
                if q > 0:
                    orders.append({"side": side, "type": "market", "qty": q})
            else:
                q = clipq(side, abs(diff))
                price = bb if side == "buy" else ba
                if q > 0:
                    orders.append({"side": side, "type": "limit",
                                   "price": round(price, 2), "qty": q})
        else:
            # at target: keep activity with a small nudge in the direction of the raw signal
            if self.idle >= 2:
                side = "buy" if (raw - pos) >= 0 else "sell"
                q = clipq(side, 1)
                if q > 0:
                    orders.append({"side": side, "type": "market", "qty": q})

        # small passive quotes one tick outside touch to collect fills in node direction
        if len(orders) < self.max_orders:
            qb = clipq("buy", 1 if diff <= 0 else 2)
            qs = clipq("sell", 1 if diff >= 0 else 2)
            if qb > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(bb - self.tick, 2), "qty": qb})
            if qs > 0 and len(orders) < self.max_orders:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(ba + self.tick, 2), "qty": qs})

        return orders[: self.max_orders]
