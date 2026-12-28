import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with an online-learned short-term
    price forecast, adaptive quote width and fast-move protection."""

    H = 5          # forecast horizon in steps
    MARK = 10      # markout horizon in steps
    NF = 4         # number of features

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.soft_pos = int(0.7 * self.max_pos)

        self.n = 0
        self.mids = []            # mid prices in ticks
        self.feats = []           # feature history
        self.preds = []           # raw forecast history
        self.ema_slow = None
        self.var_fast = 1.0
        self.var_slow = 1.0

        # recursive least squares state
        self.w = np.zeros(self.NF)
        self.P = np.eye(self.NF) * 0.05
        self.forget = 0.9995
        self.cov_py = 0.0
        self.cov_pp = 1e-6

        # fill tracking for the adaptive width
        self.last_pos = None
        self.last_cash = None
        self.pending = []
        self.extra = 0.0

        # fast-move protection
        self.stress = 0
        self.stress_dir = 0

    # ---------- helpers ----------
    def _valid(self, x):
        return x is not None and math.isfinite(x) and x > 0

    def _order(self, side, price_ticks, qty):
        return {
            "side": side,
            "type": "limit",
            "price": round(price_ticks * self.tick, 6),
            "qty": int(qty),
        }

    def _features(self, obs, mid, vol):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        wb = sum(q * 0.6 ** i for i, (_, q) in enumerate(bids[:5]))
        wa = sum(q * 0.6 ** i for i, (_, q) in enumerate(asks[:5]))
        imb = (wb - wa) / (wb + wa) if wb + wa > 0 else 0.0

        flow = 0.0
        vols = obs.get("trade_volumes") or []
        if len(vols) > 0:
            v = np.asarray(vols, dtype=float)
            k = 0.9 ** np.arange(len(v) - 1, -1, -1)
            den = float(np.sum(k * np.abs(v)))
            if den > 0:
                flow = float(np.sum(k * v)) / den

        back = self.mids[-6] if len(self.mids) >= 6 else self.mids[0]
        mom = (mid - back) / (vol * math.sqrt(5.0))
        dev = (mid - self.ema_slow) / (vol * math.sqrt(50.0))
        return np.array([
            imb,
            flow,
            max(-3.0, min(3.0, mom)),
            max(-3.0, min(3.0, dev)),
        ])

    def _learn(self, mid, vol):
        if len(self.feats) < self.H:
            return
        x = self.feats[-self.H]
        old_pred = self.preds[-self.H]
        old_mid = self.mids[-self.H - 1]
        lim = 4.0 * vol * math.sqrt(self.H)
        y = max(-lim, min(lim, mid - old_mid))

        # out-of-sample forecast quality
        self.cov_py = 0.995 * self.cov_py + 0.005 * old_pred * y
        self.cov_pp = 0.995 * self.cov_pp + 0.005 * old_pred * old_pred

        Px = self.P @ x
        g = Px / (self.forget + float(x @ Px))
        self.w = self.w + g * (y - float(self.w @ x))
        P = (self.P - np.outer(g, Px)) / self.forget
        P = 0.5 * (P + P.T)
        if np.all(np.isfinite(P)) and float(np.trace(P)) < 10.0:
            self.P = P
        else:
            self.P = np.eye(self.NF) * 0.05
        if not np.all(np.isfinite(self.w)):
            self.w = np.zeros(self.NF)

    def _track_fills(self, pos, cash, mid):
        if self.last_pos is not None:
            dq = pos - self.last_pos
            if dq != 0:
                px = -(cash - self.last_cash) / dq / self.tick
                if math.isfinite(px) and abs(px - mid) < 200:
                    self.pending.append((self.n, dq, px))
        self.last_pos = pos
        self.last_cash = cash

        while self.pending and self.n - self.pending[0][0] >= self.MARK:
            _, dq, px = self.pending.pop(0)
            edge = (mid - px) * (1 if dq > 0 else -1)
            edge = max(-5.0, min(5.0, edge))
            # widen after adverse fills, narrow after good ones
            self.extra -= 0.04 * edge * min(1.0, abs(dq) / 10.0)
            self.extra = max(0.0, min(4.0, self.extra))

        # slow decay so that quoting always resumes
        self.extra *= 0.999

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._valid(bb) or not self._valid(ba) or ba <= bb:
            return []

        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        bid_t = int(round(bb / self.tick))
        ask_t = int(round(ba / self.tick))
        mid = 0.5 * (bid_t + ask_t)
        spread = max(1, ask_t - bid_t)

        # volatility per step, in ticks
        if self.mids:
            r2 = (mid - self.mids[-1]) ** 2
            self.var_fast += 0.1 * (r2 - self.var_fast)
            a = max(0.005, 1.0 / (self.n + 10.0))
            self.var_slow += a * (min(r2, 9.0 * self.var_slow + 0.25)
                                  - self.var_slow)
        vol_slow = max(0.2, math.sqrt(max(self.var_slow, 0.0)))
        vol_fast = max(0.2, math.sqrt(max(self.var_fast, 0.0)))
        vol = max(vol_slow, vol_fast)

        self.mids.append(mid)
        if self.ema_slow is None:
            self.ema_slow = mid
        else:
            self.ema_slow += 0.02 * (mid - self.ema_slow)

        # learn from the past, then forecast
        self._learn(mid, vol_slow)
        x = self._features(obs, mid, vol_slow)
        raw = float(self.w @ x)
        cap = 2.0 * vol * math.sqrt(self.H)
        raw = max(-cap, min(cap, raw))
        self.feats.append(x)
        self.preds.append(raw)

        trust = 0.0
        if self.n > 150:
            trust = max(0.0, min(1.0, self.cov_py / (self.cov_pp + 1e-6)))
        alpha = trust * raw

        self._track_fills(pos, cash, mid)

        if len(self.mids) > 400:
            self.mids = self.mids[-100:]
            self.feats = self.feats[-100:]
            self.preds = self.preds[-100:]
        self.n += 1

        # fast-move detection
        if len(self.mids) > 10 and self.n > 30:
            move = mid - self.mids[-11]
            if abs(move) > max(6.0, 4.0 * vol_slow * math.sqrt(10.0)):
                self.stress = 12
                self.stress_dir = 1 if move > 0 else -1
        stressed = self.stress > 0
        if stressed:
            self.stress -= 1

        if self.n < 5:
            return []

        orders = []
        buy_room = max(0, self.max_pos - pos)
        sell_room = max(0, self.max_pos + pos)
        allow_buy = pos < self.soft_pos
        allow_sell = pos > -self.soft_pos

        # during a fast move, never add against it and cut bad inventory
        if stressed:
            if self.stress_dir < 0:
                allow_buy = pos < 0
                if pos > 20:
                    q = min(self.max_qty, pos)
                    orders.append(self._order("sell", bid_t, q))
                    sell_room -= q
                    allow_buy = False
            else:
                allow_sell = pos > 0
                if pos < -20:
                    q = min(self.max_qty, -pos)
                    orders.append(self._order("buy", ask_t, q))
                    buy_room -= q
                    allow_sell = False

        # take liquidity only when the forecast clearly pays for the cost
        elif self.n > 300:
            need = 0.5 * spread + 0.75 + 0.25 * vol
            lean = 1.0 * pos / self.max_pos
            if alpha - lean > need and pos < self.soft_pos:
                q = min(self.max_qty, buy_room)
                if q > 0:
                    orders.append(self._order("buy", ask_t, q))
                    buy_room -= q
                    allow_sell = False
            elif -alpha + lean > need and pos > -self.soft_pos:
                q = min(self.max_qty, sell_room)
                if q > 0:
                    orders.append(self._order("sell", bid_t, q))
                    sell_room -= q
                    allow_buy = False

        # passive quotes around an inventory-adjusted reservation price
        inv = pos / float(self.max_pos)
        skew = inv * (1.5 + 1.5 * vol + 0.5 * spread)
        res = mid + alpha - skew
        half = max(0.5, 0.25 * spread, 0.5 * vol) + self.extra
        if stressed:
            half += vol_fast

        my_bid = int(math.floor(res - half + 1e-9))
        my_ask = int(math.ceil(res + half - 1e-9))
        my_bid = min(my_bid, bid_t + 1, ask_t - 1)
        my_ask = max(my_ask, ask_t - 1, bid_t + 1)

        step = max(1, int(round(0.75 * vol)))
        layers = 1 if stressed else 3

        # orders on the reducing side may not flip the position in stress
        if stressed and self.stress_dir < 0:
            buy_room = min(buy_room, max(0, -pos))
        if stressed and self.stress_dir > 0:
            sell_room = min(sell_room, max(0, pos))

        for i in range(layers):
            if allow_buy and buy_room > 0:
                q = min(self.max_qty, buy_room)
                p = my_bid - i * step
                if p > 0:
                    orders.append(self._order("buy", p, q))
                    buy_room -= q
            if allow_sell and sell_room > 0:
                q = min(self.max_qty, sell_room)
                orders.append(self._order("sell", my_ask + i * step, q))
                sell_room -= q

        return orders[:self.max_orders]
