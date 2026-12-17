# Strategy: Spread-conditioned return learner that splits each step's volatility-normalised mid move by whether it happened in a tight or wide spread versus the spread's norm, learns online (decayed, drift-neutral ridge with a slow-EMA-deviation control) how the tight-minus-wide move flows predict the next 3-step return, orthogonalises the forecast against both slow EMA deviation and the last 4-step move, and steers inventory toward the residual forecast with mixed market and passive orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_mid = None
        self.prev_spread = None
        self.abs_ret = None
        self.spread_norm = None

        # slow EMA deviation (control, to be neutralised)
        self.ema_slow = None
        self.dev_var = 1e-4

        # short-move control
        self.mids = []

        self.f_tight = 0.0
        self.f_wide = 0.0
        self.var_tight = 1e-3
        self.var_wide = 1e-3
        self.feat_alpha = 2.0 / (4 + 1)

        self.horizon = 3
        self.hist = []

        self.lam = 0.993
        self.A = np.eye(3) * 1e-3
        self.b = np.zeros(3)
        self.ridge = np.diag([6.0, 6.0, 1.0])
        self.prior = np.array([0.2, -0.2, 0.0])
        self.y_mean = 0.0

        # orthogonalisation stats (controls: slow z, 4-step move)
        self.C = np.eye(2) * 1e-2
        self.cx = np.zeros(2)
        self.ortho_decay = 0.99
        self.pred_var = 0.05

        self.last_pos = 0
        self.idle = 0
        self.n = 0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))
        if mid <= 0:
            return []
        best_bid = float(obs.get("best_bid") or (bids[0][0] if bids else mid - self.tick))
        best_ask = float(obs.get("best_ask") or (asks[0][0] if asks else mid + self.tick))
        spread = float(obs.get("spread") or (best_ask - best_bid))
        if not (spread > 0):
            spread = self.tick

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos
        self.n += 1

        if self.prev_mid is None:
            self.prev_mid = mid
            self.prev_spread = spread
            self.abs_ret = self.tick
            self.spread_norm = spread
            self.ema_slow = mid
            self.mids.append(mid)
            return []

        ret = mid - self.prev_mid
        self.abs_ret = 0.97 * self.abs_ret + 0.03 * abs(ret)
        vol = max(self.abs_ret, 0.25 * self.tick)
        self.spread_norm = 0.99 * self.spread_norm + 0.01 * spread

        # slow EMA deviation z (control variable)
        self.ema_slow += (2.0 / 201.0) * (mid - self.ema_slow)
        dev = mid - self.ema_slow
        self.dev_var = 0.99 * self.dev_var + 0.01 * dev * dev
        zslow = max(-4.0, min(4.0, dev / math.sqrt(self.dev_var + 1e-10)))

        # 4-step move (control variable)
        self.mids.append(mid)
        if len(self.mids) > 5:
            self.mids.pop(0)
        r4 = (mid - self.mids[0]) / (vol * 2.0)
        r4 = max(-4.0, min(4.0, r4))

        # spread condition of the move
        s_move = 0.5 * (spread + self.prev_spread)
        z = math.log(max(s_move, self.tick) / max(self.spread_norm, self.tick))
        z = max(-1.5, min(1.5, z))
        w_tight = 1.0 / (1.0 + math.exp(4.0 * z))
        w_wide = 1.0 - w_tight

        r = max(-5.0, min(5.0, ret / vol))
        a = self.feat_alpha
        self.f_tight = (1 - a) * self.f_tight + a * r * w_tight
        self.f_wide = (1 - a) * self.f_wide + a * r * w_wide
        self.var_tight = 0.98 * self.var_tight + 0.02 * self.f_tight ** 2
        self.var_wide = 0.98 * self.var_wide + 0.02 * self.f_wide ** 2
        xt = self.f_tight / math.sqrt(self.var_tight + 1e-8)
        xw = self.f_wide / math.sqrt(self.var_wide + 1e-8)
        x = np.clip(np.array([xt, xw, zslow]), -4.0, 4.0)

        self.hist.append((x, mid, vol))
        if len(self.hist) > self.horizon:
            x0, m0, v0 = self.hist.pop(0)
            y = (mid - m0) / (max(v0, 0.25 * self.tick) * math.sqrt(self.horizon))
            y = max(-6.0, min(6.0, y))
            self.y_mean = 0.99 * self.y_mean + 0.01 * y
            y -= self.y_mean
            self.A = self.lam * self.A + np.outer(x0, x0)
            self.b = self.lam * self.b + x0 * y

        M = self.A + self.ridge
        rhs = self.b + self.ridge @ self.prior
        try:
            beta = np.linalg.solve(M, rhs)
        except Exception:
            beta = self.prior
        # forecast from spread-conditioned features only (control excluded)
        pred = float(beta[0] * x[0] + beta[1] * x[1])

        # orthogonalise against slow EMA deviation and the recent 4-step move
        c = np.array([zslow, r4])
        d = self.ortho_decay
        self.C = d * self.C + (1 - d) * np.outer(c, c)
        self.cx = d * self.cx + (1 - d) * c * pred
        try:
            g = np.linalg.solve(self.C + np.eye(2) * 1e-3, self.cx)
        except Exception:
            g = np.zeros(2)
        resid = pred - float(g @ c)

        self.pred_var = 0.98 * self.pred_var + 0.02 * resid * resid
        sig = resid / math.sqrt(self.pred_var + 1e-6)
        sig = max(-3.0, min(3.0, sig))

        self.prev_mid = mid
        self.prev_spread = spread

        if self.n < 20:
            return []

        target = int(round(self.max_pos * math.tanh(0.6 * sig)))
        target = max(-self.max_pos, min(self.max_pos, target))
        gap = target - pos
        orders = []
        inside = self.tick if spread > 1.5 * self.tick else 0.0

        if abs(gap) >= 4:
            q = min(self.max_qty, max(1, int(abs(gap) * 0.5)))
            orders.append({"side": "buy" if gap > 0 else "sell", "type": "market", "qty": q})
            rem = abs(gap) - q
            if rem > 0:
                q2 = min(self.max_qty, rem)
                if gap > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(best_bid + inside, 2), "qty": q2})
                else:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(best_ask - inside, 2), "qty": q2})
        elif gap != 0:
            q = min(self.max_qty, abs(gap))
            if self.idle >= 2:
                orders.append({"side": "buy" if gap > 0 else "sell", "type": "market", "qty": q})
            elif gap > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(best_bid + inside, 2), "qty": q})
            else:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(best_ask - inside, 2), "qty": q})
        else:
            if self.idle >= 2:
                dd = 1 if sig >= 0 else -1
                if abs(pos + dd) > self.max_pos:
                    dd = -dd
                orders.append({"side": "buy" if dd > 0 else "sell", "type": "market", "qty": 1})
            else:
                orders.append({"side": "buy", "type": "limit", "price": round(best_bid, 2), "qty": 1})
                orders.append({"side": "sell", "type": "limit", "price": round(best_ask, 2), "qty": 1})

        return orders[: self.max_orders]
