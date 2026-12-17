# Strategy: Trade-sign persistence forecaster that fits an online autoregressive (RLS) model of the buy/sell sign sequence of individual printed trades, iterates it forward to forecast the next few trades' net direction, residualizes that forecast against aggregate signed-volume flow, short mid momentum and a long-EWMA z-score so only the order-splitting memory structure remains, and trades toward that residual mostly with inside-spread passive orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Sign AR model (per-trade clock)
        self.L = 12
        self.H = 6
        self.P1 = np.eye(self.L) * 5.0
        self.w1 = np.zeros(self.L)
        self.lam1 = 0.995
        self.signs = []

        # Residualization model (per-step clock): [1, flow, mom, z]
        self.P2 = np.eye(4) * 10.0
        self.w2 = np.zeros(4)
        self.lam2 = 0.99
        self.res_var = 0.05

        self.prev_tr = []
        self.mids = []
        self.ema_long = None
        self.ema_var = None
        self.absmove = None
        self.flow = 0.0
        self.flow_abs = 1.0

        self.tgt_s = 0.0
        self.jitter = 0.0
        self.last_pos = 0
        self.idle = 0

    # ---------- helpers ----------
    def _rls(self, P, w, x, y, lam):
        Px = P.dot(x)
        denom = lam + float(x.dot(Px))
        if denom <= 1e-12:
            return P, w
        g = Px / denom
        e = y - float(w.dot(x))
        w = w + g * e
        P = (P - np.outer(g, Px)) / lam
        if not np.all(np.isfinite(P)) or np.trace(P) > 1e6:
            P = np.eye(len(w)) * 5.0
        if not np.all(np.isfinite(w)):
            w = np.zeros(len(w))
        return P, w

    def _new_trades(self, cur):
        prev = self.prev_tr
        if not prev:
            return cur
        n = len(cur)
        lp = len(prev)
        for k in range(min(lp, n), -1, -1):
            if k == 0:
                return cur
            if prev[lp - k:] == cur[:k]:
                return cur[k:]
        return cur

    def _forecast(self):
        if len(self.signs) < self.L:
            return 0.0
        hist = list(self.signs[-self.L:])
        total = 0.0
        for _ in range(self.H):
            x = np.array(hist[-self.L:][::-1], dtype=float)
            p = float(self.w1.dot(x))
            p = max(-1.0, min(1.0, p))
            total += p
            hist.append(p)
        return total / self.H

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = float(obs.get("mid") or 0.0)
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        if mid <= 0 or not bb or not ba or not math.isfinite(mid):
            return []
        bb = float(bb)
        ba = float(ba)
        spread = ba - bb

        # idle tracking
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # ---- new trades -> sign AR model ----
        prices = obs.get("trade_prices") or []
        vols = obs.get("trade_volumes") or []
        cur = list(zip([float(p) for p in prices], [float(v) for v in vols]))
        new = self._new_trades(cur)
        self.prev_tr = cur
        step_flow = 0.0
        for _, v in new[-50:]:
            if v == 0:
                continue
            s = 1.0 if v > 0 else -1.0
            step_flow += v
            if len(self.signs) >= self.L:
                x = np.array(self.signs[-self.L:][::-1], dtype=float)
                self.P1, self.w1 = self._rls(self.P1, self.w1, x, s, self.lam1)
            self.signs.append(s)
        if len(self.signs) > 200:
            self.signs = self.signs[-100:]

        f = self._forecast()

        # ---- step features ----
        self.flow = 0.8 * self.flow + 0.2 * step_flow
        self.flow_abs = 0.95 * self.flow_abs + 0.05 * abs(step_flow) + 1e-9
        flow_n = self.flow / (self.flow_abs + 1e-9)

        if self.mids:
            mv = abs(mid - self.mids[-1])
            self.absmove = mv if self.absmove is None else 0.95 * self.absmove + 0.05 * mv
        self.mids.append(mid)
        if len(self.mids) > 50:
            self.mids = self.mids[-50:]
        vol = max(self.absmove or self.tick, self.tick * 0.5)
        mom = (mid - self.mids[-4]) / (vol * 2.0) if len(self.mids) >= 4 else 0.0
        mom = max(-5.0, min(5.0, mom))

        if self.ema_long is None:
            self.ema_long = mid
            self.ema_var = (self.tick * 5) ** 2
        a = 0.01
        d = mid - self.ema_long
        self.ema_long += a * d
        self.ema_var = (1 - a) * self.ema_var + a * d * d
        z = d / math.sqrt(self.ema_var + 1e-12)
        z = max(-5.0, min(5.0, z))

        # ---- residualize forecast ----
        x2 = np.array([1.0, flow_n, mom, z])
        pred = float(self.w2.dot(x2))
        r = f - pred
        self.P2, self.w2 = self._rls(self.P2, self.w2, x2, f, self.lam2)
        self.res_var = 0.97 * self.res_var + 0.03 * r * r
        sig = r / math.sqrt(self.res_var + 1e-9)
        if not math.isfinite(sig):
            sig = 0.0

        # ---- target ----
        step = int(obs.get("step", 0))
        if step % 15 == 0:
            self.jitter = float(np.random.uniform(-8, 8))
        raw = 70.0 * math.tanh(sig / 1.5) + self.jitter
        self.tgt_s = 0.6 * self.tgt_s + 0.4 * raw
        tgt = int(round(max(-self.max_pos, min(self.max_pos, self.tgt_s))))
        diff = tgt - pos

        orders = []

        def clamp_qty(side, q):
            q = min(int(q), self.max_qty)
            if side == "buy":
                q = min(q, self.max_pos - pos)
            else:
                q = min(q, self.max_pos + pos)
            return max(q, 0)

        if abs(diff) >= 1:
            side = "buy" if diff > 0 else "sell"
            urgent = abs(diff) >= 25 or self.idle >= 2
            if urgent:
                remaining = abs(diff)
                n = 0
                while remaining > 0 and n < 2:
                    q = clamp_qty(side, min(remaining, self.max_qty))
                    if q <= 0:
                        break
                    orders.append({"side": side, "type": "market", "qty": q})
                    remaining -= q
                    n += 1
            else:
                q = clamp_qty(side, abs(diff))
                if q > 0:
                    if side == "buy":
                        px = bb + self.tick if spread > 1.5 * self.tick else bb
                    else:
                        px = ba - self.tick if spread > 1.5 * self.tick else ba
                    orders.append({"side": side, "type": "limit",
                                   "price": self._rp(px), "qty": q})
        elif self.idle >= 2:
            # keep active: nudge toward flat (or toward signal if flat)
            if pos > 0:
                side = "sell"
            elif pos < 0:
                side = "buy"
            else:
                side = "buy" if sig >= 0 else "sell"
            q = clamp_qty(side, 2)
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": q})

        return orders[: self.max_orders]
