# Strategy: Nonlinear analog forecaster that finds past moments whose multi-scale (1/2/4/8-step) volatility-normalized return shape and vol-ratio most resemble the present (k-nearest-neighbour on a delay embedding), predicts the next 5-step move from what followed those analogs, strips out the linear part explained by the EMA trend and 3-step return so only the nonlinear pattern edge remains, and steps toward a tanh-scaled target with passive and small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxpos = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxorders = int(params.get("max_orders_per_tick", 10))
        self.H = 5
        self.D = 5
        self.N = 600
        self.lib_X = np.zeros((self.N, self.D))
        self.lib_y = np.zeros(self.N)
        self.lib_n = 0
        self.lib_i = 0
        self.pending = []
        self.mids = []
        self.t = -1
        self.vf = None
        self.vs = None
        self.ema_f = None
        self.ema_s = None
        self.A = np.eye(3) * 1.0
        self.b = np.zeros(3)
        self.lam = 0.99
        self.res_var = 1e-4
        self.last_pos = 0
        self.idle = 0
        self.last_s = 0.0

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        tick = self.tick
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if (bb is None or not math.isfinite(bb)) and bids:
            bb = bids[0][0]
        if (ba is None or not math.isfinite(ba)) and asks:
            ba = asks[0][0]
        mid = obs.get("mid")
        if mid is None or not math.isfinite(mid) or mid <= 0:
            if bb is not None and ba is not None:
                mid = 0.5 * (bb + ba)
            elif self.mids:
                mid = self.mids[-1]
            else:
                return []
        if bb is None or not math.isfinite(bb):
            bb = mid - tick
        if ba is None or not math.isfinite(ba):
            ba = mid + tick
        spread = ba - bb
        pos = int(obs.get("position", 0))

        # idle tracking
        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        # update history and volatility
        self.t += 1
        t = self.t
        prev = self.mids[-1] if self.mids else mid
        self.mids.append(mid)
        if len(self.mids) > 64:
            self.mids = self.mids[-64:]
        r = mid - prev
        r2 = r * r
        if self.vf is None:
            self.vf = tick * tick
            self.vs = tick * tick
        self.vf = 0.9 * self.vf + 0.1 * r2
        self.vs = 0.99 * self.vs + 0.01 * r2
        sig = max(math.sqrt(self.vs), 0.5 * tick)

        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        self.ema_f += (2.0 / 11.0) * (mid - self.ema_f)
        self.ema_s += (2.0 / 61.0) * (mid - self.ema_s)

        # features (delay embedding)
        feat = None
        m = self.mids
        if len(m) >= 9:
            f = []
            for k in (1, 2, 4, 8):
                v = (mid - m[-1 - k]) / (sig * math.sqrt(k))
                f.append(max(-4.0, min(4.0, v)))
            vr = 0.5 * math.log(max(self.vf, 1e-12) / max(self.vs, 1e-12))
            f.append(max(-2.0, min(2.0, vr)))
            feat = np.array(f)
            self.pending.append((t, feat, mid, sig))

        # resolve pending outcomes into library
        while self.pending and self.pending[0][0] <= t - self.H:
            t0, f0, m0, s0 = self.pending.pop(0)
            y = (mid - m0) / (s0 * math.sqrt(self.H))
            y = max(-4.0, min(4.0, y))
            self.lib_X[self.lib_i] = f0
            self.lib_y[self.lib_i] = y
            self.lib_i = (self.lib_i + 1) % self.N
            if self.lib_n < self.N:
                self.lib_n += 1

        # analog prediction
        s = 0.0
        n = self.lib_n
        if feat is not None and n >= 50:
            X = self.lib_X[:n]
            d2 = np.sum((X - feat) ** 2, axis=1)
            k = min(25, n)
            idx = np.argpartition(d2, k - 1)[:k]
            dk = d2[idx]
            h = float(np.median(dk)) + 1e-6
            w = np.exp(-dk / h)
            pred = float(np.sum(w * self.lib_y[idx]) / (np.sum(w) + 1e-12))
            pred *= n / (n + 100.0)

            # strip linear trend / short-return component
            x = np.array([
                1.0,
                max(-5.0, min(5.0, (self.ema_f - self.ema_s) / (sig * 4.0))),
                max(-5.0, min(5.0, (mid - m[-4]) / (sig * math.sqrt(3.0)))),
            ])
            self.A = self.lam * self.A + np.outer(x, x)
            self.b = self.lam * self.b + x * pred
            beta = np.linalg.solve(self.A + 0.5 * np.eye(3), self.b)
            resid = pred - float(x @ beta)
            self.res_var = 0.98 * self.res_var + 0.02 * resid * resid
            s = resid / math.sqrt(max(self.res_var, 1e-8))
            s = max(-4.0, min(4.0, s))
        self.last_s = s

        target = int(round(self.maxpos * math.tanh(0.6 * s)))
        target = max(-self.maxpos, min(self.maxpos, target))
        diff = target - pos

        orders = []
        buy_cap = self.maxpos - pos
        sell_cap = self.maxpos + pos

        def add(side, typ, qty, price=None):
            qty = int(min(qty, self.maxq))
            if side == "buy":
                qty = min(qty, buy_cap)
            else:
                qty = min(qty, sell_cap)
            if qty <= 0 or len(orders) >= self.maxorders:
                return
            o = {"side": side, "type": typ, "qty": qty}
            if typ == "limit":
                o["price"] = self._round(price)
            orders.append(o)

        inside = spread >= 2 * tick - 1e-9
        bid_px = bb + tick if inside else bb
        ask_px = ba - tick if inside else ba

        if abs(diff) >= 8:
            side = "buy" if diff > 0 else "sell"
            mq = min(abs(diff), self.maxq)
            add(side, "market", mq)
            rest = abs(diff) - mq
            if rest > 0:
                add(side, "limit", rest, bid_px if side == "buy" else ask_px)
        elif abs(diff) >= 1:
            side = "buy" if diff > 0 else "sell"
            if self.idle >= 2:
                add(side, "market", min(abs(diff), 3))
            else:
                add(side, "limit", abs(diff), bid_px if side == "buy" else ask_px)
        else:
            if self.idle >= 2:
                if s > 0.05:
                    side = "buy"
                elif s < -0.05:
                    side = "sell"
                elif pos != 0:
                    side = "sell" if pos > 0 else "buy"
                else:
                    side = "buy" if np.random.rand() < 0.5 else "sell"
                add(side, "market", 1)
            else:
                add("buy", "limit", 1, bid_px)
                add("sell", "limit", 1, ask_px)

        return orders
