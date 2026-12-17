# Strategy: Trade-size-asymmetry trader that compares the buy/sell imbalance in trade COUNT against the imbalance in trade VOLUME over the last 50 prints (stealthy order-splitting versus large one-off prints), regresses out the part explained by the mid's fast/slow EMA spread, a 20-step breakout position and a 20-step return over a rolling ~200-step window, and steps its position toward the z-scored, trend-orthogonal residual.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.ema_fast = None
        self.ema_slow = None
        self.a_fast = 2.0 / (8 + 1)
        self.a_slow = 2.0 / (40 + 1)
        self.X = []   # rows of trend features
        self.Y = []   # count-vs-volume imbalance signal
        self.R = []   # recent residuals
        self.win = 200
        self.min_rows = 40
        self.sig = 0.0
        self.sig_alpha = 0.35
        self.last_pos = None
        self.idle = 0
        self.gain = 0.9

    def _flow_signal(self, vols):
        if not vols:
            return 0.0
        v = np.asarray(vols, dtype=float)[-50:]
        b = v[v > 0]
        s = -v[v < 0]
        nb, ns = b.size, s.size
        if nb + ns == 0:
            return 0.0
        cnt_imb = (nb - ns) / float(nb + ns)
        vb, vs = float(b.sum()), float(s.sum())
        tot = vb + vs
        vol_imb = (vb - vs) / tot if tot > 1e-12 else 0.0
        return cnt_imb - vol_imb

    def _trend_feats(self, mid):
        m = self.mids
        n = len(m)
        if n < 25:
            return None
        d = np.diff(np.asarray(m[-101:], dtype=float))
        vol = float(np.std(d)) if d.size > 5 else 0.0
        if vol < 1e-9:
            vol = self.tick
        ema_sp = (self.ema_fast - self.ema_slow) / (vol * 4.0)
        w = np.asarray(m[-20:], dtype=float)
        hi, lo = float(w.max()), float(w.min())
        brk = (2.0 * (mid - lo) / (hi - lo) - 1.0) if hi - lo > 1e-12 else 0.0
        ret = (mid - m[-21]) / (vol * math.sqrt(20.0))
        return [ema_sp, brk, ret]

    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            mid = float(obs.get("mid", 0.0) or 0.0)
            best_bid = float(obs.get("best_bid", 0.0) or 0.0)
            best_ask = float(obs.get("best_ask", 0.0) or 0.0)
            pos = int(obs.get("position", 0) or 0)

            if self.last_pos is not None and pos == self.last_pos:
                self.idle += 1
            else:
                self.idle = 0
            self.last_pos = pos

            if not (mid > 0 and math.isfinite(mid)):
                return orders

            self.mids.append(mid)
            if len(self.mids) > 300:
                self.mids = self.mids[-300:]
            if self.ema_fast is None:
                self.ema_fast = mid
                self.ema_slow = mid
            else:
                self.ema_fast += self.a_fast * (mid - self.ema_fast)
                self.ema_slow += self.a_slow * (mid - self.ema_slow)

            y = self._flow_signal(list(obs.get("trade_volumes", []) or []))
            if not math.isfinite(y):
                y = 0.0
            x = self._trend_feats(mid)

            resid = None
            if x is not None and all(math.isfinite(v) for v in x):
                self.X.append(x)
                self.Y.append(y)
                if len(self.X) > self.win:
                    self.X = self.X[-self.win:]
                    self.Y = self.Y[-self.win:]
                if len(self.X) >= self.min_rows:
                    Xa = np.asarray(self.X, dtype=float)
                    Ya = np.asarray(self.Y, dtype=float)
                    A = np.column_stack([np.ones(Xa.shape[0]), Xa])
                    # ridge-stabilized least squares
                    lam = 1e-3 * Xa.shape[0]
                    AtA = A.T @ A + lam * np.eye(A.shape[1])
                    beta = np.linalg.solve(AtA, A.T @ Ya)
                    xr = np.asarray([1.0] + x, dtype=float)
                    resid = float(y - xr @ beta)
                else:
                    resid = y - float(np.mean(self.Y))
            if resid is None or not math.isfinite(resid):
                if self.idle >= 2 and pos != 0:
                    orders.append({"side": "sell" if pos > 0 else "buy",
                                   "type": "market", "qty": 1})
                return orders

            self.R.append(resid)
            if len(self.R) > self.win:
                self.R = self.R[-self.win:]
            sd = float(np.std(self.R)) if len(self.R) >= 10 else 0.0
            z = resid / sd if sd > 1e-9 else 0.0
            z = max(-4.0, min(4.0, z))
            self.sig = (1 - self.sig_alpha) * self.sig + self.sig_alpha * z

            target = int(round(self.max_pos * math.tanh(self.gain * self.sig)))
            target = max(-self.max_pos, min(self.max_pos, target))
            diff = target - pos

            if diff == 0:
                if self.idle >= 2:
                    d = 1 if self.sig > 0 else -1
                    if abs(pos + d) > self.max_pos:
                        d = -d
                    orders.append({"side": "buy" if d > 0 else "sell",
                                   "type": "market", "qty": 1})
                return orders

            side = "buy" if diff > 0 else "sell"
            ad = abs(diff)
            have_book = best_bid > 0 and best_ask > 0 and best_ask > best_bid

            if ad >= 4 or self.idle >= 2 or not have_book:
                qty = min(self.max_qty, ad if ad >= 4 else 1)
                orders.append({"side": side, "type": "market", "qty": int(max(1, qty))})
                rem = ad - qty
                if rem > 0 and have_book and len(orders) < self.max_orders:
                    px = best_bid if side == "buy" else best_ask
                    orders.append({"side": side, "type": "limit",
                                   "price": round(px, 2),
                                   "qty": int(min(self.max_qty, rem))})
            else:
                spread = best_ask - best_bid
                if side == "buy":
                    px = best_bid + self.tick if spread > 1.5 * self.tick else best_bid
                else:
                    px = best_ask - self.tick if spread > 1.5 * self.tick else best_ask
                orders.append({"side": side, "type": "limit",
                               "price": round(px, 2),
                               "qty": int(min(self.max_qty, ad))})
        except Exception:
            return []
        return orders[: self.max_orders]
