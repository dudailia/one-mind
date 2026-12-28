import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with an online-learned short-horizon signal,
    adaptive quote width and protection against sharp one-way moves."""

    H = 5            # prediction / markout horizon in steps
    NF = 5           # number of features

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.soft_pos = 0.6 * self.max_pos

        self.n = 0
        self.mids = []
        self.var_fast = None
        self.var_slow = None
        self.ema = None

        # Recursive least squares state
        self.w = np.zeros(self.NF)
        self.P = np.eye(self.NF) * 0.05
        self.pending = []
        self.samples = 0
        self.c_pt = 0.0
        self.c_pp = 1e-6
        self.c_tt = 1e-6

        # Fill quality tracking
        self.last_pos = 0
        self.last_cash = None
        self.fills = []
        self.markout = 0.0
        self.n_fills = 0
        self.extra = 0.0
        self.was_aggressive = False
        self.stress_dir = 0
        self.stress_left = 0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            return []

    # ---------- state updates ----------

    def _update_vol(self, mid, spread):
        if self.var_fast is None:
            v0 = max(0.25 * spread, 0.5 * self.tick) ** 2
            self.var_fast = v0
            self.var_slow = v0
            self.ema = mid
            return
        d2 = (mid - self.mids[-1]) ** 2
        self.var_fast += 0.12 * (d2 - self.var_fast)
        floor = (0.25 * self.tick) ** 2
        capped = min(d2, 9.0 * max(self.var_slow, floor))
        self.var_slow += 0.015 * (capped - self.var_slow)
        self.ema += 0.04 * (mid - self.ema)

    def _update_fills(self, mid, pos, cash, spread):
        if self.last_cash is not None:
            dq = pos - self.last_pos
            if dq != 0 and not self.was_aggressive:
                price = -(cash - self.last_cash) / dq
                if abs(price - mid) < 20.0 * max(spread, self.tick):
                    side = 1 if dq > 0 else -1
                    self.fills.append((self.n, side, price))
        self.last_pos = pos
        self.last_cash = cash

        while self.fills and self.n - self.fills[0][0] >= self.H:
            _, side, price = self.fills.pop(0)
            m = side * (mid - price)
            self.n_fills += 1
            self.markout += max(0.05, 1.0 / self.n_fills) * (m - self.markout)
            if self.n_fills >= 15:
                if self.markout < 0.0:
                    self.extra += 0.25 * self.tick
                elif self.markout > 0.5 * self.tick:
                    self.extra -= 0.25 * self.tick
        self.extra *= 0.998
        self.extra = min(max(self.extra, 0.0), max(2.0 * spread, 4.0 * self.tick))

    def _learn(self, mid, scale):
        while self.pending and self.n - self.pending[0][0] >= self.H:
            _, x, m0, s0, pred = self.pending.pop(0)
            y = (mid - m0) / s0
            y = min(max(y, -6.0), 6.0)
            if self.samples > 40:
                self.c_pt += 0.01 * (pred * y - self.c_pt)
                self.c_pp += 0.01 * (pred * pred - self.c_pp)
                self.c_tt += 0.01 * (y * y - self.c_tt)
            lam = 0.999
            Px = self.P @ x
            k = Px / (lam + float(x @ Px))
            self.w = self.w + k * (y - float(self.w @ x))
            self.P = (self.P - np.outer(k, Px)) / lam
            self.P = 0.5 * (self.P + self.P.T)
            tr = float(np.trace(self.P))
            if tr > 1.0:
                self.P *= 1.0 / tr
            self.samples += 1

    def _features(self, obs, mid, scale):
        bids, asks = obs["bids"], obs["asks"]
        qb1, qa1 = float(bids[0][1]), float(asks[0][1])
        imb1 = (qb1 - qa1) / max(qb1 + qa1, 1.0)
        qb = sum(float(q) / (i + 1) for i, (_, q) in enumerate(bids))
        qa = sum(float(q) / (i + 1) for i, (_, q) in enumerate(asks))
        imb5 = (qb - qa) / max(qb + qa, 1.0)

        flow = 0.0
        vols = obs.get("trade_volumes") or []
        if len(vols) > 0:
            v = np.asarray(vols[-20:], dtype=float)
            wt = 0.85 ** np.arange(len(v) - 1, -1, -1)
            flow = float((v * wt).sum() / max((np.abs(v) * wt).sum(), 1.0))

        m3 = self.mids[-4] if len(self.mids) >= 4 else self.mids[0]
        mom = (mid - m3) / scale
        dev = (mid - self.ema) / scale
        x = np.array([0.5 * (imb1 + imb5), flow, mom, 0.5 * dev, imb1 - imb5])
        return np.clip(x, -4.0, 4.0)

    # ---------- decision ----------

    def _decide(self, obs):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        if not bids or not asks:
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
        self.n += 1

        self._update_vol(mid, spread)
        self.mids.append(mid)
        if len(self.mids) > 200:
            del self.mids[:100]

        self._update_fills(mid, pos, cash, spread)
        self.was_aggressive = False

        sig_fast = math.sqrt(max(self.var_fast, 0.0))
        sig_slow = math.sqrt(max(self.var_slow, 0.0))
        sigma = max(sig_fast, sig_slow, 0.25 * tick)
        scale = max(sig_slow, 0.5 * tick) * math.sqrt(self.H)

        # Learned forecast, shrunk by its realised out-of-sample skill
        self._learn(mid, scale)
        x = self._features(obs, mid, scale)
        pred = float(np.clip(self.w @ x, -3.0, 3.0))
        self.pending.append((self.n, x, mid, scale, pred))
        shrink, corr = 0.0, 0.0
        if self.samples > 120:
            shrink = min(max(self.c_pt / max(self.c_pp, 1e-6), 0.0), 1.0)
            corr = self.c_pt / math.sqrt(max(self.c_pp * self.c_tt, 1e-9))
            if corr < 0.03:
                shrink = 0.0
        alpha = shrink * pred * scale
        fair = mid + alpha

        # Detect violent one-way moves
        if len(self.mids) > 10:
            move = mid - self.mids[-11]
            z = move / (max(sig_slow, 0.5 * tick) * math.sqrt(10.0))
            if abs(z) > 4.0 and sig_fast > 1.8 * max(sig_slow, 0.5 * tick):
                self.stress_dir = 1 if z > 0 else -1
                self.stress_left = 8
        if self.stress_left > 0:
            self.stress_left -= 1
        else:
            self.stress_dir = 0

        orders = []
        buy_room = max(self.max_pos - pos, 0)
        sell_room = max(self.max_pos + pos, 0)

        # Cut positions that are on the wrong side of a violent move
        if self.stress_dir != 0 and pos * self.stress_dir < 0 and abs(pos) > 20:
            left = min(abs(pos) - 20, 2 * self.max_qty)
            side = "sell" if pos > 0 else "buy"
            book = bids if pos > 0 else asks
            px = float(book[min(1, len(book) - 1)][0])
            while left > 0:
                q = min(left, self.max_qty)
                orders.append(self._limit(side, px, q))
                left -= q
            self.was_aggressive = True
            return orders[: self.max_orders]

        # Take liquidity only when a proven signal clearly pays the spread
        take = 0
        hurdle = 0.5 * spread + 0.75 * tick + 0.25 * sigma
        if corr > 0.12 and self.samples > 250 and self.stress_dir == 0:
            if alpha > hurdle and pos < self.soft_pos:
                take = 1
            elif alpha < -hurdle and pos > -self.soft_pos:
                take = -1
        if take == 1:
            q = int(min(self.max_qty, float(asks[0][1]), buy_room))
            if q > 0:
                orders.append(self._limit("buy", ba, q))
                buy_room -= q
                self.was_aggressive = True
        elif take == -1:
            q = int(min(self.max_qty, float(bids[0][1]), sell_room))
            if q > 0:
                orders.append(self._limit("sell", bb, q))
                sell_room -= q
                self.was_aggressive = True

        # Passive quotes around an inventory-adjusted reservation price
        inv = pos / float(self.max_pos)
        skew = max(1.5 * tick, 0.6 * spread, 2.0 * sigma)
        res = fair - inv * skew
        edge = max(0.5 * tick, 0.25 * spread, 0.35 * sigma) + self.extra
        if self.stress_dir != 0:
            edge += sigma

        improve = tick if spread > 2.5 * tick else 0.0
        eps = 1e-6
        bid_px = math.floor((res - edge) / tick + eps) * tick
        ask_px = math.ceil((res + edge) / tick - eps) * tick
        bid_px = min(bid_px, bb + improve, ba - tick)
        ask_px = max(ask_px, ba - improve, bb + tick)

        # When inventory is heavy, make sure the reducing side is competitive
        if pos > self.soft_pos:
            ask_px = min(ask_px, max(ba, bb + tick))
        elif pos < -self.soft_pos:
            bid_px = max(bid_px, min(bb, ba - tick))

        if ask_px - bid_px < tick * 0.5:
            ask_px = bid_px + tick

        step = max(1, int(round(max(0.35 * spread, 0.5 * sigma) / tick))) * tick
        base = self.max_qty if self.n > 20 else max(1, self.max_qty // 3)

        allow_buy = take != -1
        allow_sell = take != 1
        if self.stress_dir < 0 and pos >= 0:
            allow_buy = False
        if self.stress_dir > 0 and pos <= 0:
            allow_sell = False

        def size_for(direction):
            same = pos * direction
            if same <= 0:
                return base
            f = 1.0 - same / self.soft_pos
            return int(round(base * max(f, 0.0)))

        bq, sq = size_for(1), size_for(-1)
        for lvl in range(3):
            if allow_buy and bq > 0 and buy_room > 0:
                p = bid_px - lvl * step
                q = min(bq, buy_room)
                if p > 0:
                    orders.append(self._limit("buy", p, q))
                    buy_room -= q
            if allow_sell and sq > 0 and sell_room > 0:
                p = ask_px + lvl * step
                q = min(sq, sell_room)
                orders.append(self._limit("sell", p, q))
                sell_room -= q

        return orders[: self.max_orders]

    def _limit(self, side, price, qty):
        p = round(round(price / self.tick) * self.tick, 6)
        return {"side": side, "type": "limit", "price": float(p), "qty": int(qty)}
