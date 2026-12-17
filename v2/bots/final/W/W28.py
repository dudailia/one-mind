# Strategy: Hidden-accumulation flow-divergence trader that reconstructs newly printed signed trade volume, measures 60-step cumulative order flow, strips out (via rolling exponentially weighted regression) everything explained by the 60-step mid return, the 3-step mid move and the trade-VWAP-minus-mid gap, and rides the residual "unpriced" accumulation or distribution toward a smoothed continuous target position.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.W = 60
        self.mid_hist = []
        self.flow_hist = []
        self.prev_trades = None
        self.alpha = 0.01
        self.nx = 3
        self.mx = np.zeros(self.nx)
        self.my = 0.0
        self.Cxx = np.eye(self.nx) * 1.0
        self.Cxy = np.zeros(self.nx)
        self.m2 = {"R": None, "r3": None, "gap": None, "F": None}
        self.sig = 0.0
        self.sig_var = 1.0
        self.n_upd = 0
        self.last_pos = 0
        self.idle = 0
        self.prev_mid = None

    def _mid(self, obs):
        m = obs.get("mid")
        try:
            m = float(m)
        except Exception:
            m = float("nan")
        if not math.isfinite(m) or m <= 0:
            try:
                m = 0.5 * (float(obs.get("best_bid")) + float(obs.get("best_ask")))
            except Exception:
                m = float("nan")
            if not math.isfinite(m) or m <= 0:
                m = self.prev_mid if self.prev_mid is not None else 100.0
        return m

    def _trades(self, obs):
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        k = min(len(tp), len(tv))
        out = []
        for i in range(len(tp) - k, len(tp)):
            j = i - (len(tp) - k) + (len(tv) - k)
            try:
                p = float(tp[i])
                v = float(tv[j])
            except Exception:
                continue
            if math.isfinite(p) and math.isfinite(v):
                out.append((p, v))
        return out

    def _new_flow(self, cur):
        prev = self.prev_trades
        self.prev_trades = cur
        if prev is None:
            return 0.0
        new = cur
        lp = len(prev)
        for s in range(lp + 1):
            tail = prev[s:]
            lt = len(tail)
            if lt <= len(cur) and cur[:lt] == tail:
                new = cur[lt:]
                break
        return float(sum(v for _, v in new))

    def _norm(self, key, val):
        a = 0.02
        m = self.m2[key]
        if m is None:
            m = val * val if val != 0 else 1e-8
        m = (1 - a) * m + a * val * val
        self.m2[key] = m
        return val / (math.sqrt(m) + 1e-9)

    def _vwap(self, trades, mid):
        if not trades:
            return mid
        t = trades[-20:]
        p = np.array([x[0] for x in t])
        v = np.abs(np.array([x[1] for x in t]))
        s = v.sum()
        if s <= 0:
            return mid
        return float((p * v).sum() / s)

    def on_tick(self, obs: dict) -> list:
        pos = int(obs.get("position", 0))
        mid = self._mid(obs)
        self.prev_mid = mid
        trades = self._trades(obs)
        flow = self._new_flow(trades)
        vwap = self._vwap(trades, mid)

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        self.mid_hist.append(mid)
        self.flow_hist.append(flow)
        if len(self.mid_hist) > self.W + 1:
            self.mid_hist = self.mid_hist[-(self.W + 1):]
        if len(self.flow_hist) > self.W:
            self.flow_hist = self.flow_hist[-self.W:]

        target = 0
        if len(self.mid_hist) >= self.W + 1:
            F = float(sum(self.flow_hist))
            R = mid - self.mid_hist[0]
            r3 = mid - self.mid_hist[-4]
            gap = vwap - mid
            x = np.array([self._norm("R", R), self._norm("r3", r3),
                          self._norm("gap", gap)], dtype=float)
            y = self._norm("F", F)
            x = np.clip(x, -6.0, 6.0)
            y = max(-6.0, min(6.0, y))

            try:
                beta = np.linalg.solve(self.Cxx + 1e-3 * np.eye(self.nx), self.Cxy)
            except Exception:
                beta = np.zeros(self.nx)
            if not np.all(np.isfinite(beta)):
                beta = np.zeros(self.nx)
            dx = x - self.mx
            resid = (y - self.my) - float(beta @ dx)

            a = self.alpha
            self.mx = (1 - a) * self.mx + a * x
            self.my = (1 - a) * self.my + a * y
            dx2 = x - self.mx
            dy2 = y - self.my
            self.Cxx = (1 - a) * self.Cxx + a * np.outer(dx2, dx2)
            self.Cxy = (1 - a) * self.Cxy + a * dx2 * dy2
            self.n_upd += 1

            if not math.isfinite(resid):
                resid = 0.0
            self.sig = 0.88 * self.sig + 0.12 * resid
            self.sig_var = 0.98 * self.sig_var + 0.02 * self.sig * self.sig
            if self.n_upd > 30:
                z = self.sig / math.sqrt(self.sig_var + 1e-9)
                z = max(-2.5, min(2.5, z))
                target = int(round(z * 40.0))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        orders = []
        if abs(diff) >= 1:
            side = "buy" if diff > 0 else "sell"
            rem = abs(diff)
            n = 0
            while rem > 0 and n < min(2, self.max_orders):
                q = min(rem, self.max_qty)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                rem -= q
                n += 1
        elif self.idle >= 2:
            if pos >= self.max_pos:
                d = -1
            elif pos <= -self.max_pos:
                d = 1
            else:
                d = 1 if self.sig >= 0 else -1
            side = "buy" if d > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": 1})
        return orders
