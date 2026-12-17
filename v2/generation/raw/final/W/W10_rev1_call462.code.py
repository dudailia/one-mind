# Strategy: Volume-profile magnet trader that builds a slowly decaying volume-at-price histogram from newly printed trades, measures the asymmetry of traded volume just above versus just below the current price (price is drawn toward the denser nearby node), regresses out the part of that asymmetry explained by the mid's fast/slow EMA spread and 5-step return over a rolling window, and works a position toward the residual signal with passive and small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.bin_w = self.tick * 2
        self.K = 8                 # bins each side for nearby asymmetry
        self.tau = 900.0           # profile decay time constant (steps)
        self.profile = {}
        self.scale = 1.0
        self.prev_px = []
        self.prev_vol = []
        self.mids = []
        self.ema_f = None
        self.ema_s = None
        self.rv = None
        self.reg_n = 200
        self.hist_y = []
        self.hist_x = []
        self.res_hist = []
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

    def _add_trades(self, trades):
        w = self.scale
        for p, v in trades:
            if not math.isfinite(p) or p <= 0:
                continue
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

    # ---------- raw profile signal ----------
    def _asym(self, mid):
        if not self.profile:
            return 0.0
        cb = int(round(mid / self.bin_w))
        up = 0.0
        dn = 0.0
        for i in range(1, self.K + 1):
            wgt = 1.0 / i          # nearer nodes pull harder
            up += wgt * self.profile.get(cb + i, 0.0)
            dn += wgt * self.profile.get(cb - i, 0.0)
        tot = up + dn
        if tot <= 0:
            return 0.0
        return (up - dn) / tot

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = float(obs.get("mid", 0.0))
        bb = float(obs.get("best_bid", mid))
        ba = float(obs.get("best_ask", mid))
        pos = int(obs.get("position", 0))
        px = [float(p) for p in obs.get("trade_prices", [])]
        vol = [float(v) for v in obs.get("trade_volumes", [])]

        if mid <= 0 or not math.isfinite(mid):
            return []

        self._advance_decay()
        self._add_trades(self._new_trades(px, vol))
        self.prev_px = px
        self.prev_vol = vol

        # mid features for orthogonalization
        if self.mids:
            r = mid - self.mids[-1]
            self.rv = r * r if self.rv is None else 0.97 * self.rv + 0.03 * r * r
        self.mids.append(mid)
        if len(self.mids) > 20:
            self.mids = self.mids[-20:]
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        self.ema_f += (mid - self.ema_f) * (2.0 / 11.0)
        self.ema_s += (mid - self.ema_s) * (2.0 / 41.0)
        vol_scale = math.sqrt(self.rv) if self.rv else self.tick
        vol_scale = max(vol_scale, 0.5 * self.tick)
        x1 = (self.ema_f - self.ema_s) / (vol_scale * 4.0)
        x2 = 0.0
        if len(self.mids) >= 6:
            x2 = (self.mids[-1] - self.mids[-6]) / (vol_scale * math.sqrt(5.0))

        y = self._asym(mid)
        self.hist_y.append(y)
        self.hist_x.append((1.0, x1, x2))
        if len(self.hist_y) > self.reg_n:
            self.hist_y = self.hist_y[-self.reg_n:]
            self.hist_x = self.hist_x[-self.reg_n:]

        resid = y
        if len(self.hist_y) >= 30:
            X = np.array(self.hist_x)
            Y = np.array(self.hist_y)
            A = X.T @ X + np.diag([1e-6, 1.0, 1.0])
            beta = np.linalg.solve(A, X.T @ Y)
            resid = y - float(np.dot(beta, np.array([1.0, x1, x2])))
        self.res_hist.append(resid)
        if len(self.res_hist) > self.reg_n:
            self.res_hist = self.res_hist[-self.reg_n:]
        sd = float(np.std(self.res_hist)) if len(self.res_hist) >= 20 else 0.2
        sd = max(sd, 0.02)
        z = resid / sd

        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        raw = math.tanh(z / 1.5) * self.max_pos * 0.75
        self.smooth_target = 0.5 * self.smooth_target + 0.5 * raw
        target = int(round(self.smooth_target))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        if bb <= 0 or ba <= 0 or ba < bb:
            bb = mid - self.tick
            ba = mid + self.tick

        orders = []

        def clipq(side, q):
            q = int(min(q, self.max_qty))
            if side == "buy":
                q = min(q, self.max_pos - pos)
            else:
                q = min(q, self.max_pos + pos)
            return max(q, 0)

        if abs(diff) >= 8:
            side = "buy" if diff > 0 else "sell"
            q = clipq(side, abs(diff) // 2 + 1)
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": q})
            rest = clipq(side, abs(diff) - q)
            if rest > 0:
                price = bb if side == "buy" else ba
                orders.append({"side": side, "type": "limit",
                               "price": round(price, 2), "qty": rest})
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
        elif self.idle >= 2:
            side = "buy" if (raw - pos) >= 0 else "sell"
            q = clipq(side, 1)
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": q})

        # light passive quotes one tick outside the touch, skewed toward the magnet
        if len(orders) < self.max_orders:
            qb = clipq("buy", 2 if z > 0 else 1)
            qs = clipq("sell", 2 if z < 0 else 1)
            if qb > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(bb - self.tick, 2), "qty": qb})
            if qs > 0 and len(orders) < self.max_orders:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(ba + self.tick, 2), "qty": qs})

        return orders[: self.max_orders]
