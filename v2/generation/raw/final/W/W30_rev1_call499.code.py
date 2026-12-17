# Strategy: Nonlinear microstructure-state analog forecaster that finds past moments whose order-book and trade-flow state (touch queue imbalance, 5-level depth imbalance, spread, depth level vs baseline, print-flow imbalance) most resembles the present via kernel k-nearest-neighbours, predicts the next 15-step move from what followed those analogs, strips out everything linearly explained by the state features themselves and by recent mid returns/EMA trend so only the interaction edge remains, and steps toward a tanh-scaled target with passive and small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxpos = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxorders = int(params.get("max_orders_per_tick", 10))
        self.H = 15
        self.D = 5
        self.N = 800
        self.lib_X = np.zeros((self.N, self.D))
        self.lib_y = np.zeros(self.N)
        self.lib_n = 0
        self.lib_i = 0
        self.pending = []
        self.mids = []
        self.t = -1
        self.vs = None
        self.ema_f = None
        self.ema_s = None
        self.fmu = np.zeros(self.D)
        self.fvar = np.ones(self.D)
        self.fn = 0
        self.depth_base = None
        self.P = 9
        self.A = np.eye(self.P)
        self.b = np.zeros(self.P)
        self.lam = 0.995
        self.res_var = 1e-2
        self.last_pos = 0
        self.idle = 0
        self.s_smooth = 0.0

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
        spread = max(ba - bb, tick)
        pos = int(obs.get("position", 0))

        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        self.t += 1
        t = self.t
        prev = self.mids[-1] if self.mids else mid
        self.mids.append(mid)
        if len(self.mids) > 32:
            self.mids = self.mids[-32:]
        r = mid - prev
        if self.vs is None:
            self.vs = tick * tick
        self.vs = 0.99 * self.vs + 0.01 * r * r
        sig = max(math.sqrt(self.vs), 0.5 * tick)

        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        self.ema_f += (2.0 / 11.0) * (mid - self.ema_f)
        self.ema_s += (2.0 / 61.0) * (mid - self.ema_s)

        # ---- microstructure state features ----
        bq1 = float(bids[0][1]) if bids else 0.0
        aq1 = float(asks[0][1]) if asks else 0.0
        l1_imb = (bq1 - aq1) / (bq1 + aq1 + 1e-9)
        bd = float(sum(q for _, q in bids[:5]))
        ad = float(sum(q for _, q in asks[:5]))
        d_imb = (bd - ad) / (bd + ad + 1e-9)
        tot = bd + ad + 1e-9
        if self.depth_base is None:
            self.depth_base = tot
        self.depth_base = 0.98 * self.depth_base + 0.02 * tot
        depth_lvl = math.log(tot / (self.depth_base + 1e-9))
        spr_ticks = spread / tick
        tv = obs.get("trade_volumes") or []
        recent = tv[-20:]
        if recent:
            sv = float(sum(recent))
            av = float(sum(abs(v) for v in recent)) + 1e-9
            flow = sv / av
        else:
            flow = 0.0
        raw = np.array([l1_imb, d_imb, spr_ticks, depth_lvl, flow])

        # running standardisation
        self.fn += 1
        a = max(0.01, 1.0 / self.fn)
        delta = raw - self.fmu
        self.fmu = self.fmu + a * delta
        self.fvar = (1 - a) * self.fvar + a * delta * delta
        feat = np.clip((raw - self.fmu) / np.sqrt(self.fvar + 1e-9), -3.0, 3.0)
        if self.fn < 5:
            feat = np.zeros(self.D)

        self.pending.append((t, feat, mid, sig))
        while self.pending and self.pending[0][0] <= t - self.H:
            t0, f0, m0, s0 = self.pending.pop(0)
            y = (mid - m0) / (s0 * math.sqrt(self.H))
            y = max(-4.0, min(4.0, y))
            self.lib_X[self.lib_i] = f0
            self.lib_y[self.lib_i] = y
            self.lib_i = (self.lib_i + 1) % self.N
            if self.lib_n < self.N:
                self.lib_n += 1

        # ---- analog prediction ----
        s = 0.0
        n = self.lib_n
        m = self.mids
        if n >= 60 and len(m) >= 11:
            X = self.lib_X[:n]
            d2 = np.sum((X - feat) ** 2, axis=1)
            k = min(30, n)
            idx = np.argpartition(d2, k - 1)[:k]
            dk = d2[idx]
            h = float(np.median(dk)) + 1e-6
            w = np.exp(-dk / h)
            pred = float(np.sum(w * self.lib_y[idx]) / (np.sum(w) + 1e-12))
            pred *= n / (n + 150.0)

            # strip linear part: state features themselves + mid trend/returns
            def cl(v):
                return max(-5.0, min(5.0, v))
            x = np.concatenate((
                [1.0],
                feat,
                [cl((self.ema_f - self.ema_s) / (sig * 4.0)),
                 cl((mid - m[-4]) / (sig * math.sqrt(3.0))),
                 cl((mid - m[-11]) / (sig * math.sqrt(10.0)))],
            ))
            self.A = self.lam * self.A + np.outer(x, x)
            self.b = self.lam * self.b + x * pred
            beta = np.linalg.solve(self.A + 0.5 * np.eye(self.P), self.b)
            resid = pred - float(x @ beta)
            self.res_var = 0.99 * self.res_var + 0.01 * resid * resid
            s = resid / math.sqrt(max(self.res_var, 1e-8))
            s = max(-4.0, min(4.0, s))

        # mild smoothing to match the 15-step horizon
        self.s_smooth = 0.6 * self.s_smooth + 0.4 * s
        sig_use = self.s_smooth

        target = int(round(self.maxpos * math.tanh(0.7 * sig_use)))
        target = max(-self.maxpos, min(self.maxpos, target))
        diff = target - pos

        orders = []
        buy_cap = self.maxpos - pos
        sell_cap = self.maxpos + pos

        def add(side, typ, qty, price=None):
            nonlocal buy_cap, sell_cap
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
            if side == "buy":
                buy_cap -= qty
            else:
                sell_cap -= qty

        inside = spread >= 2 * tick - 1e-9
        bid_px = bb + tick if inside else bb
        ask_px = ba - tick if inside else ba

        if abs(diff) >= 10:
            side = "buy" if diff > 0 else "sell"
            mq = min(abs(diff), self.maxq)
            add(side, "market", mq)
            rest = abs(diff) - mq
            if rest > 0:
                add(side, "limit", rest, bid_px if side == "buy" else ask_px)
        elif abs(diff) >= 1:
            side = "buy" if diff > 0 else "sell"
            if self.idle >= 2:
                add(side, "market", min(abs(diff), 4))
            else:
                add(side, "limit", abs(diff), bid_px if side == "buy" else ask_px)
        else:
            if self.idle >= 2:
                if sig_use > 0.05:
                    side = "buy"
                elif sig_use < -0.05:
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
