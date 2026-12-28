import math
import numpy as np


class Strategy:
    """Adaptive market maker: online short-horizon forecast, inventory skew,
    markout-based quote width, and protection during violent one-way moves."""

    H = 5          # forecast / markout horizon in steps
    NF = 6         # number of features
    WARMUP = 150   # learned samples before the forecast is used

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.var_fast = self.tick ** 2
        self.var_slow = self.tick ** 2
        self.ema_fast = None
        self.ema_slow = None

        # Recursive least squares state
        self.w = np.zeros(self.NF)
        self.P = np.eye(self.NF) * 0.05
        self.pending = []      # (features, raw prediction, mid, vol)
        self.n_learn = 0
        self.e_py = 0.0
        self.e_pp = 1e-6

        # Fill quality tracking
        self.last_pos = 0
        self.last_cash = None
        self.fills = []        # (tick index, signed qty, price)
        self.width_mult = 1.0
        self.t = 0

    # ---------- helpers ----------
    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-6) * self.tick, 6)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-6) * self.tick, 6)

    def _track_fills(self, pos, cash, mid, vol):
        if self.last_cash is not None:
            dq = pos - self.last_pos
            if dq != 0:
                px = -(cash - self.last_cash) / dq
                if abs(px - mid) < 0.1 * mid:
                    self.fills.append((self.t, dq, px))
        self.last_pos = pos
        self.last_cash = cash

        while self.fills and self.t - self.fills[0][0] >= self.H:
            _, dq, px = self.fills.pop(0)
            side = 1.0 if dq > 0 else -1.0
            score = side * (mid - px) / max(vol, self.tick)
            score = max(-2.0, min(2.0, score))
            weight = min(1.0, abs(dq) / 10.0)
            # Widen after adverse fills, tighten slowly after good ones
            rate = 0.04 if score < 0 else 0.02
            self.width_mult *= math.exp(-rate * weight * score)
            self.width_mult = max(0.5, min(4.0, self.width_mult))

    def _learn(self, mid):
        if len(self.pending) < self.H:
            return
        x, pred, m0, v0 = self.pending.pop(0)
        y = max(-5.0, min(5.0, (mid - m0) / v0))

        # Out-of-sample forecast quality
        self.e_py = 0.995 * self.e_py + 0.005 * pred * y
        self.e_pp = 0.995 * self.e_pp + 0.005 * pred * pred

        lam = 0.999
        Px = self.P @ x
        k = Px / (lam + float(x @ Px))
        self.w = self.w + k * (y - float(self.w @ x))
        self.P = (self.P - np.outer(k, Px)) / lam
        self.P = 0.5 * (self.P + self.P.T)
        tr = float(np.trace(self.P))
        if tr > 1.0:
            self.P *= 1.0 / tr
        self.n_learn += 1

    def _features(self, obs, mid, vol):
        bids, asks = obs["bids"], obs["asks"]
        b1, a1 = float(bids[0][1]), float(asks[0][1])
        imb1 = (b1 - a1) / max(b1 + a1, 1e-9)
        bs = float(sum(q for _, q in bids))
        as_ = float(sum(q for _, q in asks))
        imb5 = (bs - as_) / max(bs + as_, 1e-9)

        vols = [float(v) for v in list(obs.get("trade_volumes") or [])[-10:]]
        tot = sum(abs(v) for v in vols)
        flow = sum(vols) / tot if tot > 0 else 0.0

        def clip(z):
            return max(-3.0, min(3.0, z))

        ret = clip((mid - self.mids[-2]) / vol) if len(self.mids) > 1 else 0.0
        d_fast = clip((mid - self.ema_fast) / (2.0 * vol))
        d_slow = clip((mid - self.ema_slow) / (5.0 * vol))
        return np.array([imb1, imb5, flow, ret, d_fast, d_slow])

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._step(obs)
        except Exception:
            return []

    def _step(self, obs):
        self.t += 1
        if not obs.get("bids") or not obs.get("asks"):
            return []
        bb, ba = float(obs["best_bid"]), float(obs["best_ask"])
        mid = float(obs["mid"])
        if not (math.isfinite(bb) and math.isfinite(ba) and math.isfinite(mid)):
            return []
        if ba <= bb:
            return []

        tick = self.tick
        spread = ba - bb
        pos = int(obs["position"])
        cash = float(obs["cash"])

        # Volatility and moving averages
        if self.mids:
            d2 = (mid - self.mids[-1]) ** 2
            self.var_fast = 0.90 * self.var_fast + 0.10 * d2
            cap = 25.0 * self.var_slow + tick ** 2
            self.var_slow = 0.99 * self.var_slow + 0.01 * min(d2, cap)
            self.ema_fast += 0.2 * (mid - self.ema_fast)
            self.ema_slow += 0.03 * (mid - self.ema_slow)
        else:
            self.ema_fast = mid
            self.ema_slow = mid
        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-100:]

        slow = max(math.sqrt(self.var_slow), 0.25 * tick)
        fast = max(math.sqrt(self.var_fast), 0.25 * tick)
        vol = max(slow, 0.7 * fast)

        self._track_fills(pos, cash, mid, vol)
        self._learn(mid)

        # Forecast
        x = self._features(obs, mid, vol)
        pred = max(-2.0, min(2.0, float(self.w @ x)))
        self.pending.append((x, pred, mid, vol))

        alpha = 0.0
        if self.n_learn > self.WARMUP:
            shrink = max(0.0, min(1.0, self.e_py / max(self.e_pp, 1e-6)))
            alpha = shrink * pred * vol
        else:
            # Mild prior: lean toward the heavier side of the book
            alpha = 0.15 * float(x[0]) * spread

        # Violent-move detection
        look = min(10, len(self.mids) - 1)
        z = 0.0
        if look >= 3 and self.t > 20:
            move = mid - self.mids[-1 - look]
            z = move / (max(slow, 0.5 * tick) * math.sqrt(look))
        crash = z < -3.5
        spike = z > 3.5

        # Reservation price and quote width
        frac = pos / float(self.max_pos)
        skew = frac * (1.2 * vol * math.sqrt(self.H) + 0.5 * spread)
        fair = mid + alpha
        res = fair - skew
        half = max(0.5 * tick, 0.35 * vol) * self.width_mult
        if fast > 2.5 * slow:
            half *= 1.5
        half_buy = half * (1.0 - 0.7 * max(0.0, -frac))
        half_sell = half * (1.0 - 0.7 * max(0.0, frac))

        orders = []
        buy_room = max(0, self.max_pos - pos)
        sell_room = max(0, self.max_pos + pos)

        # Aggressive orders: only when the forecast pays for the spread,
        # or to cut a position caught on the wrong side of a violent move
        margin = 0.5 * tick + 0.25 * vol
        take = 0
        if crash and pos > 20 and alpha <= 0.5 * vol:
            take = -1
        elif spike and pos < -20 and alpha >= -0.5 * vol:
            take = 1
        elif self.n_learn > self.WARMUP:
            if res > ba + margin and pos < 0.6 * self.max_pos:
                take = 1
            elif res < bb - margin and pos > -0.6 * self.max_pos:
                take = -1

        if take > 0:
            q = min(self.max_qty, buy_room)
            if q > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(ba, 6), "qty": int(q)})
                buy_room -= q
        elif take < 0:
            q = min(self.max_qty, sell_room)
            if q > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(bb, 6), "qty": int(q)})
                sell_room -= q

        # Passive quotes
        step = max(tick, 0.5 * vol)
        levels = 3

        quote_buy = take >= 0 and not (crash and pos >= 0)
        quote_sell = take <= 0 and not (spike and pos <= 0)

        if quote_buy:
            top = min(res - half_buy, bb + tick, ba - tick)
            if pos >= 0:
                budget = int(round(30 * (1.0 - frac)))
            else:
                budget = max(30, min(-pos, 30))
            budget = min(budget, buy_room)
            last = None
            for i in range(levels):
                if budget <= 0 or len(orders) >= self.max_orders:
                    break
                p = self._floor(top - i * step)
                if last is not None and p >= last:
                    p = round(last - tick, 6)
                if p <= 0:
                    break
                q = min(self.max_qty, budget)
                orders.append({"side": "buy", "type": "limit",
                               "price": p, "qty": int(q)})
                budget -= q
                last = p

        if quote_sell:
            top = max(res + half_sell, ba - tick, bb + tick)
            if pos <= 0:
                budget = int(round(30 * (1.0 + frac)))
            else:
                budget = 30
            budget = min(budget, sell_room)
            last = None
            for i in range(levels):
                if budget <= 0 or len(orders) >= self.max_orders:
                    break
                p = self._ceil(top + i * step)
                if last is not None and p <= last:
                    p = round(last + tick, 6)
                q = min(self.max_qty, budget)
                orders.append({"side": "sell", "type": "limit",
                               "price": p, "qty": int(q)})
                budget -= q
                last = p

        # Never let our own passive quotes cross each other
        buys = [o["price"] for o in orders if o["side"] == "buy"]
        sells = [o["price"] for o in orders if o["side"] == "sell"]
        if buys and sells and max(buys) >= min(sells):
            keep = "sell" if pos > 0 else "buy"
            orders = [o for o in orders if o["side"] == keep]

        return orders[: self.max_orders]
