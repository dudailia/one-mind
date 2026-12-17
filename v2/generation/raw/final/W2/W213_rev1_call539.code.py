# Strategy: Slow anchor-reversion trader that measures how far the mid has drifted from a rolling 300-step volume-weighted reference price, uses online RLS to strip out the part explained by book depth imbalance, short-term trade flow, 8/30-step returns and EMA trend, and gradually leans inventory against the residual long-horizon dislocation using mostly small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.H = 300
        self.ref_px = []
        self.ref_sum = 0.0
        self.mids = []
        self.hist_cap = 64
        self.prev_tp = []
        self.prev_tv = []
        self.var_ret = None
        self.flow_ema = 0.0
        self.flow_var = 1.0
        self.ema_f = None
        self.ema_s = None
        self.nf = 6
        self.w = np.zeros(self.nf)
        self.P = np.eye(self.nf) * 10.0
        self.lam = 0.998
        self.e_var = 1.0
        self.tgt = 0.0
        self.last_pos = 0
        self.idle = 0
        self.dither = 1
        self.n = 0

    def _new_trades(self, tp, tv):
        pp, pv = self.prev_tp, self.prev_tv
        n_cur, n_prev = len(tp), len(pp)
        if n_prev == 0:
            return tp, tv
        k_best = 0
        for k in range(min(n_cur, n_prev), 0, -1):
            off = n_prev - k
            ok = True
            for i in range(k):
                if tp[i] != pp[off + i] or tv[i] != pv[off + i]:
                    ok = False
                    break
            if ok:
                k_best = k
                break
        return tp[k_best:], tv[k_best:]

    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            mid = float(obs["mid"])
            bb = float(obs["best_bid"])
            ba = float(obs["best_ask"])
            pos = int(obs["position"])
            tp = list(obs.get("trade_prices", []) or [])
            tv = list(obs.get("trade_volumes", []) or [])
            bids = obs.get("bids", []) or []
            asks = obs.get("asks", []) or []
            self.n += 1

            if pos != self.last_pos:
                self.idle = 0
            else:
                self.idle += 1
            self.last_pos = pos

            # --- new prints: step VWAP for reference, flow for control ---
            np_, nv = self._new_trades(tp, tv)
            self.prev_tp, self.prev_tv = tp, tv
            vol = 0.0
            pv = 0.0
            flow = 0.0
            for p, v in zip(np_, nv):
                a = abs(float(v))
                vol += a
                pv += a * float(p)
                flow += float(v)
            step_px = pv / vol if vol > 0 else mid
            self.ref_px.append(step_px)
            self.ref_sum += step_px
            if len(self.ref_px) > self.H:
                self.ref_sum -= self.ref_px.pop(0)
            ref = self.ref_sum / len(self.ref_px)

            self.flow_ema = 0.7 * self.flow_ema + 0.3 * flow
            self.flow_var = 0.98 * self.flow_var + 0.02 * flow * flow
            fz = self.flow_ema / (math.sqrt(self.flow_var) + 1e-6)

            tb = sum(float(q) for _, q in bids[:5])
            ta = sum(float(q) for _, q in asks[:5])
            imb = (tb - ta) / (tb + ta) if (tb + ta) > 0 else 0.0

            if self.mids:
                r = mid - self.mids[-1]
                self.var_ret = r * r if self.var_ret is None else 0.99 * self.var_ret + 0.01 * r * r
            self.ema_f = mid if self.ema_f is None else self.ema_f + 0.1 * (mid - self.ema_f)
            self.ema_s = mid if self.ema_s is None else self.ema_s + 0.02 * (mid - self.ema_s)
            self.mids.append(mid)
            if len(self.mids) > self.hist_cap:
                self.mids = self.mids[-self.hist_cap:]

            sigma = math.sqrt(self.var_ret) if self.var_ret else 0.0
            sigma = max(sigma, 0.5 * self.tick)

            if self.n > 60 and len(self.mids) > 31:
                Heff = max(30.0, min(float(self.H), len(self.ref_px) / 2.0))
                dev = (mid - ref) / (sigma * math.sqrt(Heff))
                dev = max(-5.0, min(5.0, dev))
                trend = (self.ema_f - self.ema_s) / (sigma * 5.0)
                r8 = (mid - self.mids[-9]) / (sigma * math.sqrt(8))
                r30 = (mid - self.mids[-31]) / (sigma * math.sqrt(30))
                cl = lambda z: max(-5.0, min(5.0, z))
                x = np.array([1.0, cl(imb * 3.0), cl(fz), cl(r8), cl(r30), cl(trend)])
                e = dev - float(self.w @ x)
                Px = self.P @ x
                g = Px / (self.lam + float(x @ Px))
                self.w = self.w + g * e
                self.P = (self.P - np.outer(g, Px)) / self.lam
                if not np.all(np.isfinite(self.P)) or np.abs(self.P).max() > 1e6 or not np.all(np.isfinite(self.w)):
                    self.P = np.eye(self.nf) * 10.0
                    self.w = np.zeros(self.nf)
                self.e_var = 0.99 * self.e_var + 0.01 * e * e
                ez = e / (math.sqrt(self.e_var) + 1e-6)
                raw = -self.max_pos * math.tanh(0.6 * ez)
                self.tgt = 0.93 * self.tgt + 0.07 * raw
            else:
                self.tgt *= 0.95

            tgt = max(-self.max_pos, min(self.max_pos, self.tgt))
            target = int(round(tgt))
            gap = target - pos

            def mkt(side, qty):
                q = int(min(self.max_qty, max(0, qty)))
                if side == "buy":
                    q = min(q, self.max_pos - pos)
                else:
                    q = min(q, self.max_pos + pos)
                if q > 0 and len(orders) < self.max_orders:
                    orders.append({"side": side, "type": "market", "qty": q})

            def lim(side, price, qty):
                q = int(min(self.max_qty, max(0, qty)))
                if q > 0 and len(orders) < self.max_orders:
                    orders.append({"side": side, "type": "limit",
                                   "price": round(round(price / self.tick) * self.tick, 2), "qty": q})

            ag = abs(gap)
            side = "buy" if gap > 0 else "sell"
            if ag >= 2:
                m = min(5, ag)
                mkt(side, m)
                rest = ag - m
                if rest > 0:
                    lim(side, bb if side == "buy" else ba, rest)
            elif ag == 1:
                lim(side, bb if side == "buy" else ba, 1)
                if self.idle >= 2:
                    mkt(side, 1)
            else:
                if self.idle >= 2:
                    frac = tgt - pos
                    if abs(frac) > 0.15:
                        s = "buy" if frac > 0 else "sell"
                    else:
                        s = "buy" if self.dither > 0 else "sell"
                        self.dither = -self.dither
                    if abs(pos) >= self.max_pos:
                        s = "sell" if pos > 0 else "buy"
                    mkt(s, 1)
        except Exception:
            return []
        return orders
