# Strategy: Medium-horizon (60-step) price/flow divergence trader that compares cumulative signed trade volume against the volatility-normalised mid move, removes via online RLS the part explained by EMA trend and 8/30-step returns, and holds inventory betting that price catches up to the residual flow it has not yet reflected.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.W = 60
        self.hist_cap = 400
        self.mids = []
        self.cv = []           # cumulative signed volume per step
        self.cum_flow = 0.0
        self.prev_tp = []
        self.prev_tv = []
        self.var_ret = None
        self.var_flow = None
        self.ema_f = None
        self.ema_s = None
        # RLS orthogonalisation
        self.nf = 4
        self.w = np.zeros(self.nf)
        self.P = np.eye(self.nf) * 10.0
        self.lam = 0.995
        self.e_var = 1.0
        self.tgt = 0.0
        self.last_pos = 0
        self.idle = 0

    def _new_trades(self, tp, tv):
        pp, pv = self.prev_tp, self.prev_tv
        n_cur, n_prev = len(tp), len(pp)
        k_best = 0
        for k in range(min(n_cur, n_prev), 0, -1):
            ok = True
            off = n_prev - k
            for i in range(k):
                if tp[i] != pp[off + i] or tv[i] != pv[off + i]:
                    ok = False
                    break
            if ok:
                k_best = k
                break
        if n_prev == 0:
            k_best = 0
        return tv[k_best:]

    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            mid = float(obs["mid"])
            bb = float(obs["best_bid"])
            ba = float(obs["best_ask"])
            spread = float(obs.get("spread", ba - bb))
            pos = int(obs["position"])
            tp = list(obs.get("trade_prices", []) or [])
            tv = list(obs.get("trade_volumes", []) or [])

            if pos != self.last_pos:
                self.idle = 0
            else:
                self.idle += 1
            self.last_pos = pos

            # --- new trade flow this step ---
            new_v = self._new_trades(tp, tv)
            flow = float(sum(new_v)) if new_v else 0.0
            self.prev_tp, self.prev_tv = tp, tv
            self.cum_flow += flow

            # --- volatility / flow scale ---
            if self.mids:
                r = mid - self.mids[-1]
                self.var_ret = r * r if self.var_ret is None else 0.97 * self.var_ret + 0.03 * r * r
            if self.var_flow is None:
                self.var_flow = flow * flow + 1.0
            else:
                self.var_flow = 0.98 * self.var_flow + 0.02 * flow * flow

            self.ema_f = mid if self.ema_f is None else self.ema_f + 0.1 * (mid - self.ema_f)
            self.ema_s = mid if self.ema_s is None else self.ema_s + 0.02 * (mid - self.ema_s)

            self.mids.append(mid)
            self.cv.append(self.cum_flow)
            if len(self.mids) > self.hist_cap:
                self.mids = self.mids[-self.hist_cap:]
                self.cv = self.cv[-self.hist_cap:]

            W = self.W
            sigma = math.sqrt(self.var_ret) if self.var_ret else 0.0
            sigma = max(sigma, 0.5 * self.tick)
            fsd = math.sqrt(max(self.var_flow, 1e-9)) + 1e-6

            if len(self.mids) > W + 1:
                zP = (mid - self.mids[-W - 1]) / (sigma * math.sqrt(W))
                zF = (self.cum_flow - self.cv[-W - 1]) / (fsd * math.sqrt(W))
                zP = max(-4.0, min(4.0, zP))
                zF = max(-4.0, min(4.0, zF))
                d = zF - zP

                trend = (self.ema_f - self.ema_s) / (sigma * 5.0)
                r8 = (mid - self.mids[-9]) / (sigma * math.sqrt(8))
                r30 = (mid - self.mids[-31]) / (sigma * math.sqrt(30))
                x = np.array([1.0,
                              max(-5.0, min(5.0, trend)),
                              max(-5.0, min(5.0, r8)),
                              max(-5.0, min(5.0, r30))])
                e = d - float(self.w @ x)
                Px = self.P @ x
                g = Px / (self.lam + float(x @ Px))
                self.w = self.w + g * e
                self.P = (self.P - np.outer(g, Px)) / self.lam
                if not np.all(np.isfinite(self.P)) or np.abs(self.P).max() > 1e6:
                    self.P = np.eye(self.nf) * 10.0
                    self.w = np.zeros(self.nf)

                self.e_var = 0.98 * self.e_var + 0.02 * e * e
                ez = e / (math.sqrt(self.e_var) + 1e-6)
                raw = self.max_pos * math.tanh(0.7 * ez)
                self.tgt = 0.8 * self.tgt + 0.2 * raw
            else:
                self.tgt *= 0.9

            target = int(round(max(-self.max_pos, min(self.max_pos, self.tgt))))
            gap = target - pos

            def lim(side, price, qty):
                q = int(min(self.max_qty, max(0, qty)))
                if q > 0 and len(orders) < self.max_orders:
                    orders.append({"side": side, "type": "limit",
                                   "price": round(price / self.tick) * self.tick, "qty": q})

            def mkt(side, qty):
                q = int(min(self.max_qty, max(0, qty)))
                if q > 0 and len(orders) < self.max_orders:
                    orders.append({"side": side, "type": "market", "qty": q})

            improve = spread > 1.5 * self.tick
            if len(self.mids) <= W + 1:
                # warm-up: small two-sided passive quotes, lean toward flat
                q_b = 2 if pos < 20 else 0
                q_a = 2 if pos > -20 else 0
                lim("buy", bb, q_b)
                lim("sell", ba, q_a)
                if self.idle >= 3:
                    if pos > 0:
                        mkt("sell", 1)
                    else:
                        mkt("buy", 1)
                return orders

            ag = abs(gap)
            side = "buy" if gap > 0 else "sell"
            if ag >= 3:
                m = min(self.max_qty, ag // 2)
                mkt(side, m)
                rest = ag - m
                px = (bb + self.tick if improve else bb) if side == "buy" else (ba - self.tick if improve else ba)
                lim(side, px, rest)
            elif ag >= 1:
                px = (bb + self.tick if improve else bb) if side == "buy" else (ba - self.tick if improve else ba)
                lim(side, px, ag)
                if self.idle >= 2:
                    mkt(side, 1)
            else:
                # at target: small passive two-sided quotes around it to stay active
                if pos < self.max_pos:
                    lim("buy", bb, 1)
                if pos > -self.max_pos:
                    lim("sell", ba, 1)
                if self.idle >= 3:
                    s = "buy" if self.tgt >= pos else "sell"
                    mkt(s, 1)
        except Exception:
            return []
        return orders
