# Strategy: Trade-impact-asymmetry trader that measures, over a ~60-trade window, whether buyer-initiated prints move the price more than seller-initiated prints (a sign of informed buying or selling), removes the part explained by drift and by a slow EMA trend proxy, and holds a medium-horizon inventory in the direction of the residual asymmetry while quoting passively around it.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.n = 0
        self.prev_trades = []
        self.last_trade_px = None
        # per-trade impact statistics
        self.a_imp = 1.0 / 60.0
        self.buy_imp = 0.0
        self.sell_imp = 0.0
        self.mean_dp = 0.0
        self.abs_dp = None
        self.n_trades = 0
        # trend proxy for orthogonalisation
        self.ema_f = None
        self.ema_s = None
        self.prev_mid = None
        self.var = None
        self.cov_st = 0.0
        self.var_t = 1e-6
        self.mean_s = 0.0
        self.mean_t = 0.0
        self.res_var = None
        self.res_ema = 0.0
        self.last_pos = 0
        self.idle = 0

    def _new_trades(self, prices, vols):
        old = self.prev_trades
        cur = list(zip(prices, vols))
        if not old:
            return cur
        m = len(old)
        for k in range(min(m, len(cur)), 0, -1):
            if old[m - k:] == cur[:k]:
                return cur[k:]
        return cur

    def on_tick(self, obs: dict) -> list:
        try:
            mid = float(obs.get("mid", 0.0) or 0.0)
        except Exception:
            return []
        if not (mid > 0) or mid != mid:
            return []
        pos = int(obs.get("position", 0) or 0)
        try:
            bb = float(obs.get("best_bid"))
            ba = float(obs.get("best_ask"))
        except Exception:
            bb, ba = mid - self.tick, mid + self.tick
        if not (bb > 0) or bb != bb:
            bb = mid - self.tick
        if not (ba > 0) or ba != ba:
            ba = mid + self.tick
        if ba <= bb:
            ba = bb + self.tick
        prices = list(obs.get("trade_prices", []) or [])
        vols = list(obs.get("trade_volumes", []) or [])
        self.n += 1

        # ---- per-trade impact asymmetry
        new = self._new_trades(prices, vols)
        self.prev_trades = list(zip(prices, vols))[-50:]
        a = self.a_imp
        for p, v in new:
            try:
                p = float(p)
                v = float(v)
            except Exception:
                continue
            if not (p > 0):
                continue
            if self.last_trade_px is not None and v != 0:
                dp = p - self.last_trade_px
                aa = max(a, 1.0 / (self.n_trades + 2.0))
                self.mean_dp += aa * (dp - self.mean_dp)
                if self.abs_dp is None:
                    self.abs_dp = abs(dp)
                else:
                    self.abs_dp += aa * (abs(dp) - self.abs_dp)
                if v > 0:
                    self.buy_imp += aa * (dp - self.buy_imp)
                else:
                    self.sell_imp += aa * (-dp - self.sell_imp)
                self.n_trades += 1
            self.last_trade_px = p

        denom = (self.abs_dp if self.abs_dp else 0.0) + 0.25 * self.tick
        # drift-neutral asymmetry: buys' impact minus sells' impact, net of common drift
        s_raw = (self.buy_imp - self.sell_imp - 2.0 * self.mean_dp) / denom

        # ---- slow trend proxy (only used to remove trend-correlated part)
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        else:
            self.ema_f += (mid - self.ema_f) / 20.0
            self.ema_s += (mid - self.ema_s) / 100.0
        if self.prev_mid is not None:
            d = mid - self.prev_mid
            av = max(1.0 / (self.n + 1.0), 1.0 / 300.0)
            self.var = d * d if self.var is None else self.var + av * (d * d - self.var)
        self.prev_mid = mid
        sig = math.sqrt(self.var) if self.var else 0.0
        sig = max(sig, 0.5 * self.tick)
        t_raw = (self.ema_f - self.ema_s) / (sig * math.sqrt(50.0))

        ar = max(1.0 / (self.n + 1.0), 1.0 / 300.0)
        self.mean_s += ar * (s_raw - self.mean_s)
        self.mean_t += ar * (t_raw - self.mean_t)
        ds = s_raw - self.mean_s
        dt = t_raw - self.mean_t
        self.cov_st += ar * (ds * dt - self.cov_st)
        self.var_t += ar * (dt * dt - self.var_t)
        beta = self.cov_st / (self.var_t + 1e-9)
        beta = max(-5.0, min(5.0, beta))
        resid = s_raw - beta * t_raw
        # light smoothing (medium horizon, ~10 steps)
        self.res_ema += 0.1 * (resid - self.res_ema)
        if self.res_var is None:
            self.res_var = self.res_ema * self.res_ema + 1e-4
        else:
            self.res_var += ar * (self.res_ema * self.res_ema - self.res_var)
        rz = self.res_ema / (math.sqrt(self.res_var) + 1e-6)

        warm = min(1.0, self.n_trades / 40.0)
        target = 0.8 * self.max_pos * math.tanh(rz / 1.2) * warm
        tgt = int(round(max(-self.max_pos, min(self.max_pos, target))))

        # ---- activity tracking
        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        orders = []
        diff = tgt - pos
        buy_room = self.max_pos - pos
        sell_room = self.max_pos + pos

        if abs(diff) >= 3:
            q = min(self.max_qty, abs(diff))
            if diff > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(ba, 2), "qty": int(q)})
                buy_room -= q
            else:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(bb, 2), "qty": int(q)})
                sell_room -= q
        elif self.idle >= 2:
            lean = 1 if (diff > 0 or (diff == 0 and rz >= 0)) else -1
            if lean > 0 and buy_room < 2:
                lean = -1
            if lean < 0 and sell_room < 2:
                lean = 1
            if lean > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(ba, 2), "qty": 2})
                buy_room -= 2
            else:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(bb, 2), "qty": 2})
                sell_room -= 2

        # ---- passive two-sided quotes skewed toward target
        spread = ba - bb
        if spread > 1.5 * self.tick:
            pb = bb + self.tick
            pa = ba - self.tick
        else:
            pb = bb
            pa = ba
        bq = 3 if diff > 0 else 1
        sq = 3 if diff < 0 else 1
        if len(orders) < self.max_orders and buy_room >= bq:
            orders.append({"side": "buy", "type": "limit",
                           "price": round(pb, 2), "qty": int(bq)})
        if len(orders) < self.max_orders and sell_room >= sq:
            orders.append({"side": "sell", "type": "limit",
                           "price": round(pa, 2), "qty": int(sq)})

        return orders
