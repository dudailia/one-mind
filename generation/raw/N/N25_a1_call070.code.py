import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        p = params or {}
        self.tick = float(p.get("tick_size", 0.01)) or 0.01
        self.max_pos = max(1, int(p.get("max_position", 100)))
        self.max_qty = max(1, int(p.get("max_order_qty", 10)))
        self.max_orders = max(1, int(p.get("max_orders_per_tick", 10)))

        self.prev_mid = None
        self.var = self.tick * self.tick
        self.ema_f = None
        self.ema_s = None

        # Online predictor (recursive least squares with forgetting)
        # features: [microprice dev (ticks), book imbalance, trade flow, momentum (ticks)]
        self.H = 3
        self.lam = 0.998
        self.prior = np.array([0.5, 0.3, 0.3, 0.0], dtype=float)
        self.theta = self.prior.copy()
        self.P = np.eye(4) * 1.0
        self.hist = []
        self.n_upd = 0

    # ------------------------------------------------------------------ utils
    @staticmethod
    def _ok(v):
        try:
            v = float(v)
        except Exception:
            return False
        return math.isfinite(v) and v > 0.0

    def _px(self, t):
        return round(t * self.tick, 8)

    # ------------------------------------------------------------------- main
    def on_tick(self, obs: dict) -> list:
        try:
            orders = self._run(obs)
        except Exception:
            orders = []
        return orders[: self.max_orders]

    def _rls_update(self, x0, y):
        Px = self.P.dot(x0)
        denom = self.lam + float(x0.dot(Px))
        if denom <= 1e-12 or not math.isfinite(denom):
            return
        k = Px / denom
        err = y - float(self.theta.dot(x0))
        th = self.theta + k * err
        P = (self.P - np.outer(k, Px)) / self.lam
        if not (np.all(np.isfinite(th)) and np.all(np.isfinite(P))):
            self.theta = self.prior.copy()
            self.P = np.eye(4)
            return
        tr = float(np.trace(P))
        if tr > 40.0:
            P *= 40.0 / tr
        self.theta = np.clip(th, -5.0, 5.0)
        self.P = 0.5 * (P + P.T)
        self.n_upd += 1

    def _run(self, obs):
        tick = self.tick
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._ok(bb):
            bb = float(bids[0][0]) if bids and self._ok(bids[0][0]) else None
        if not self._ok(ba):
            ba = float(asks[0][0]) if asks and self._ok(asks[0][0]) else None
        if bb is None and ba is None:
            return []
        if bb is None:
            bb = float(ba) - tick
        if ba is None:
            ba = float(bb) + tick
        bb = float(bb)
        ba = float(ba)
        if ba <= bb:
            ba = bb + tick
        mid = obs.get("mid")
        mid = float(mid) if self._ok(mid) else 0.5 * (bb + ba)

        bb_t = int(round(bb / tick))
        ba_t = int(round(ba / tick))
        spread_t = max(1, ba_t - bb_t)

        pos = int(obs.get("position", 0) or 0)

        # ---- volatility
        if self.prev_mid is not None:
            dm = mid - self.prev_mid
            self.var = 0.97 * self.var + 0.03 * dm * dm
        self.prev_mid = mid
        sigma_t = math.sqrt(max(self.var, 0.0)) / tick

        # ---- momentum
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        else:
            self.ema_f += 0.2 * (mid - self.ema_f)
            self.ema_s += 0.03 * (mid - self.ema_s)
        mom_t = max(-10.0, min(10.0, (self.ema_f - self.ema_s) / tick))

        # ---- book features
        w = (1.0, 0.6, 0.4, 0.25, 0.15)
        bv = 0.0
        av = 0.0
        for i, lv in enumerate(bids[:5]):
            bv += w[i] * float(lv[1])
        for i, lv in enumerate(asks[:5]):
            av += w[i] * float(lv[1])
        imb = (bv - av) / (bv + av) if (bv + av) > 0 else 0.0

        bq1 = float(bids[0][1]) if bids else 0.0
        aq1 = float(asks[0][1]) if asks else 0.0
        if bq1 + aq1 > 0:
            micro = (bb * aq1 + ba * bq1) / (bq1 + aq1)
        else:
            micro = mid
        micro_t = max(-5.0, min(5.0, (micro - mid) / tick))

        tv = obs.get("trade_volumes") or []
        recent = tv[-20:]
        s = 0.0
        a = 0.0
        for v in recent:
            fv = float(v)
            s += fv
            a += abs(fv)
        flow = s / a if a > 0 else 0.0

        x = np.array([micro_t, imb, flow, mom_t], dtype=float)

        # ---- online learning of short-horizon mid move
        self.hist.append((x, mid))
        if len(self.hist) > self.H:
            x0, m0 = self.hist.pop(0)
            y = max(-20.0, min(20.0, (mid - m0) / tick))
            self._rls_update(x0, y)

        pred_t = float(self.theta.dot(x))
        lim = max(3.0, 2.0 * spread_t)
        pred_t = max(-lim, min(lim, pred_t))

        # ---- reservation price with inventory skew
        inv = pos / float(self.max_pos)
        skew_t = inv * 2.0 * (1.0 + 0.5 * spread_t + sigma_t)
        res_t = mid / tick + pred_t - skew_t

        if spread_t <= 2:
            half = 0.5 * spread_t
        else:
            half = max(1.0, 0.5 * spread_t - 1.0)
        half += 0.2 * max(0.0, sigma_t - spread_t)
        half = max(half, 0.5)

        bid_t = int(math.floor(res_t - half + 1e-9))
        ask_t = int(math.ceil(res_t + half - 1e-9))

        orders = []
        cap_buy = max(0, self.max_pos - pos)
        cap_sell = max(0, self.max_pos + pos)

        # ---- risk reduction / signal taking (marketable limits)
        take_buy = 0
        take_sell = 0
        hard = int(0.9 * self.max_pos)
        if pos > hard:
            take_sell = min(self.max_qty, pos - int(0.7 * self.max_pos))
        elif pos < -hard:
            take_buy = min(self.max_qty, -pos - int(0.7 * self.max_pos))
        elif self.n_upd > 300:
            thr = spread_t + 1.0
            if pred_t > thr and pos < 0.5 * self.max_pos:
                take_buy = max(1, self.max_qty // 2)
            elif pred_t < -thr and pos > -0.5 * self.max_pos:
                take_sell = max(1, self.max_qty // 2)

        if take_buy > 0:
            q = min(take_buy, cap_buy, int(aq1) if aq1 > 0 else take_buy)
            if q > 0:
                orders.append({"side": "buy", "type": "limit", "price": self._px(ba_t), "qty": int(q)})
                cap_buy -= q
            ask_t = max(ask_t, ba_t + 1)
        if take_sell > 0:
            q = min(take_sell, cap_sell, int(bq1) if bq1 > 0 else take_sell)
            if q > 0:
                orders.append({"side": "sell", "type": "limit", "price": self._px(bb_t), "qty": int(q)})
                cap_sell -= q
            bid_t = min(bid_t, bb_t - 1)

        # never cross passively, never self-cross
        bid_t = min(bid_t, ba_t - 1)
        ask_t = max(ask_t, bb_t + 1)
        if ask_t <= bid_t:
            ask_t = bid_t + 1

        # ---- size scaling by inventory
        soft = 0.8 * self.max_pos
        buy_scale = 1.0 if pos <= 0 else max(0.0, 1.0 - pos / soft)
        sell_scale = 1.0 if pos >= 0 else max(0.0, 1.0 + pos / soft)
        qb = int(math.ceil(self.max_qty * buy_scale)) if buy_scale > 0 else 0
        qs = int(math.ceil(self.max_qty * sell_scale)) if sell_scale > 0 else 0

        step = max(1, int(round(0.5 * spread_t + 0.5 * sigma_t)))
        offsets = (0, step, 2 * step + 1, 4 * step + 2)

        slots = self.max_orders - len(orders)
        per_side = max(0, min(len(offsets), slots // 2))

        buys = []
        sells = []
        for off in offsets[:per_side]:
            pb = bid_t - off
            if qb > 0 and cap_buy > 0 and pb > 0:
                q = min(qb, cap_buy)
                buys.append({"side": "buy", "type": "limit", "price": self._px(pb), "qty": int(q)})
                cap_buy -= q
            ps = ask_t + off
            if qs > 0 and cap_sell > 0 and ps > 0:
                q = min(qs, cap_sell)
                sells.append({"side": "sell", "type": "limit", "price": self._px(ps), "qty": int(q)})
                cap_sell -= q

        # interleave so the most important (closest) quotes survive truncation
        for i in range(max(len(buys), len(sells))):
            if i < len(buys):
                orders.append(buys[i])
            if i < len(sells):
                orders.append(sells[i])

        return orders[: self.max_orders]
