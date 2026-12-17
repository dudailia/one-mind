# Strategy: Quote-penetration trader that detects newly printed trades executing through or inside the prior step's quotes (sweeps, inside-spread prints, touch-depletion), residualises these urgency signals online against trend, returns, total flow and top-of-book imbalance, learns by RLS how the residual predicts 12-step mid returns, and trades toward the resulting inventory target.
import math
import numpy as np


class _RLS:
    def __init__(self, nx, ny, lam, delta):
        self.nx = nx
        self.ny = ny
        self.lam = lam
        self.delta = delta
        self.P = np.eye(nx) * delta
        self.W = np.zeros((nx, ny))
        self.n = 0

    def predict(self, x):
        return self.W.T @ x

    def update(self, x, y):
        Px = self.P @ x
        den = self.lam + float(x @ Px)
        if den <= 1e-12:
            return
        g = Px / den
        err = y - self.W.T @ x
        self.W += np.outer(g, err)
        self.P = (self.P - np.outer(g, Px)) / self.lam
        self.P = 0.5 * (self.P + self.P.T)
        tr = float(np.trace(self.P))
        if not np.isfinite(tr) or tr > 1e6 * self.nx:
            self.P = np.eye(self.nx) * self.delta
        if not np.all(np.isfinite(self.W)):
            self.W = np.zeros((self.nx, self.ny))
        self.n += 1


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.H = 12
        self.prev_tp = []
        self.prev_tv = []
        self.prev_bid = None
        self.prev_ask = None
        self.prev_bsz = 1.0
        self.prev_asz = 1.0
        self.last_mid = None
        self.var = (self.tick ** 2)
        self.ema_f = None
        self.ema_s = None
        self.mids = []
        self.avg_size = 1.0
        self.f_sweep = 0.0
        self.f_inside = 0.0
        self.f_deplete = 0.0
        self.flow = 0.0
        self.stage1 = _RLS(5, 3, 0.995, 10.0)
        self.stage2 = _RLS(3, 1, 0.998, 5.0)
        self.hist = []
        self.fc_var = 1e-4
        self.prior = np.array([0.5, 0.2, 0.3])
        self.last_pos = 0
        self.idle = 0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _new_trades(self, tp, tv):
        ptp, ptv = self.prev_tp, self.prev_tv
        n_prev, n_cur = len(ptp), len(tp)
        if n_prev == 0:
            return tp, tv
        kmax = min(n_prev, n_cur)
        k = 0
        for kk in range(kmax, 0, -1):
            if ptp[n_prev - kk:] == tp[:kk] and ptv[n_prev - kk:] == tv[:kk]:
                k = kk
                break
        return tp[k:], tv[k:]

    def _rnd(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _run(self, obs):
        tick = self.tick
        mid = float(obs["mid"])
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = float(obs.get("best_bid") or 0.0)
        ba = float(obs.get("best_ask") or 0.0)
        if bb <= 0 or not np.isfinite(bb):
            bb = mid - tick
        if ba <= 0 or not np.isfinite(ba) or ba <= bb:
            ba = max(bb + tick, mid + tick)
        bsz = float(bids[0][1]) if bids else 1.0
        asz = float(asks[0][1]) if asks else 1.0
        pos = int(obs.get("position", 0))

        # volatility & trend
        if self.last_mid is not None:
            d = mid - self.last_mid
            self.var = 0.97 * self.var + 0.03 * d * d
        sigma = max(math.sqrt(self.var), 0.5 * tick)
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        self.ema_f += (2.0 / 11.0) * (mid - self.ema_f)
        self.ema_s += (2.0 / 41.0) * (mid - self.ema_s)
        self.mids.append(mid)
        if len(self.mids) > 64:
            self.mids.pop(0)

        # new prints relative to prior quotes
        tp = list(obs.get("trade_prices") or [])
        tv = list(obs.get("trade_volumes") or [])
        m = min(len(tp), len(tv))
        tp, tv = tp[:m], tv[:m]
        ntp, ntv = self._new_trades(tp, tv)
        sweep = inside = deplete = flow_now = 0.0
        if self.prev_bid is not None:
            pb, pa = self.prev_bid, self.prev_ask
            half = 0.5 * tick
            for p, v in zip(ntp, ntv):
                p = float(p)
                v = float(v)
                av = abs(v)
                if av <= 0:
                    continue
                self.avg_size = 0.98 * self.avg_size + 0.02 * av
                nv = v / max(self.avg_size, 1e-9)
                flow_now += nv
                if v > 0:
                    if p > pa + half:
                        sweep += nv * min(5.0, 1.0 + (p - pa) / tick)
                    elif p < pa - half and p > pb + half:
                        inside += nv
                    elif abs(p - pa) <= half:
                        deplete += min(2.0, av / max(self.prev_asz, 1.0))
                else:
                    if p < pb - half:
                        sweep += nv * min(5.0, 1.0 + (pb - p) / tick)
                    elif p > pb + half and p < pa - half:
                        inside += nv
                    elif abs(p - pb) <= half:
                        deplete -= min(2.0, av / max(self.prev_bsz, 1.0))
        a = 0.15
        self.f_sweep = (1 - a) * self.f_sweep + a * sweep
        self.f_inside = (1 - a) * self.f_inside + a * inside
        self.f_deplete = (1 - a) * self.f_deplete + a * deplete
        self.flow = (1 - a) * self.flow + a * flow_now

        # controls
        trend = (self.ema_f - self.ema_s) / sigma
        if len(self.mids) > 8:
            r8 = (mid - self.mids[-9]) / (sigma * math.sqrt(8.0))
        else:
            r8 = 0.0
        imb = (bsz - asz) / max(bsz + asz, 1.0)
        x = np.array([1.0, np.clip(trend, -10, 10), np.clip(r8, -10, 10),
                      np.clip(self.flow, -10, 10), imb])
        f = np.array([self.f_sweep, self.f_inside, self.f_deplete])
        f = np.clip(f, -20, 20)
        resid = f - self.stage1.predict(x)
        self.stage1.update(x, f)

        # learn forecast of 12-step normalized return
        self.hist.append((resid.copy(), mid, sigma))
        if len(self.hist) > self.H + 1:
            self.hist.pop(0)
        if len(self.hist) == self.H + 1:
            r0, m0, s0 = self.hist[0]
            y = (mid - m0) / (s0 * math.sqrt(self.H))
            y = float(np.clip(y, -4.0, 4.0))
            self.stage2.update(r0, np.array([y]))

        w_rls = self.stage2.W[:, 0]
        blend = min(1.0, self.stage2.n / 300.0)
        w = blend * w_rls + (1.0 - blend) * self.prior
        fc = float(w @ resid)
        if not np.isfinite(fc):
            fc = 0.0
        self.fc_var = 0.98 * self.fc_var + 0.02 * fc * fc
        z = fc / (math.sqrt(self.fc_var) + 1e-9)
        target = int(round(0.9 * self.maxp * math.tanh(z / 1.2)))
        target = max(-self.maxp, min(self.maxp, target))

        # activity tracking
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        orders = []
        diff = target - pos

        def add(side, typ, qty, price=None):
            qty = int(qty)
            if side == "buy":
                qty = min(qty, self.maxp - pos)
            else:
                qty = min(qty, self.maxp + pos)
            qty = min(qty, self.maxq)
            if qty <= 0 or len(orders) >= self.maxo:
                return
            o = {"side": side, "type": typ, "qty": qty}
            if typ == "limit":
                o["price"] = self._rnd(price)
            orders.append(o)

        spread = ba - bb
        if abs(diff) >= 4 or (self.idle >= 2 and diff != 0):
            q = abs(diff)
            if diff > 0:
                add("buy", "limit", q, ba + tick)
            else:
                add("sell", "limit", q, bb - tick)
        elif diff != 0:
            if diff > 0:
                px = bb + tick if spread > 1.5 * tick else bb
                add("buy", "limit", abs(diff), px)
            else:
                px = ba - tick if spread > 1.5 * tick else ba
                add("sell", "limit", abs(diff), px)
        elif self.idle >= 2:
            side = "buy" if z >= 0 else "sell"
            if side == "buy" and pos >= self.maxp:
                side = "sell"
            elif side == "sell" and pos <= -self.maxp:
                side = "buy"
            if side == "buy":
                add("buy", "limit", 1, ba + tick)
            else:
                add("sell", "limit", 1, bb - tick)

        # save state
        self.prev_tp = tp
        self.prev_tv = tv
        self.prev_bid = bb
        self.prev_ask = ba
        self.prev_bsz = bsz
        self.prev_asz = asz
        self.last_mid = mid
        return orders
