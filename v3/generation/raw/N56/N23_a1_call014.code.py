import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with an online-learned short-term price
    forecast, adverse-selection-based quote widening and a fast-move guard."""

    H = 8          # forecast horizon in steps
    NF = 6         # number of features
    WARMUP = 20

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.soft_pos = int(0.6 * self.max_pos)
        self.mids = []
        self.n = 0

        self.var_fast = None
        self.var_slow = None
        self.ema_slow = None
        self.avg_spread = None

        # online regression state
        self.A = np.zeros((self.NF, self.NF))
        self.b = np.zeros(self.NF)
        self.pending = []      # (tick index, features, sigma, raw prediction)
        self.pp = 0.0          # EW mean of prediction^2
        self.py = 0.0          # EW mean of prediction * outcome
        self.n_obs = 0

        # fill quality tracking
        self.last_pos = 0
        self.fills = []        # (tick index, sign, mid when quoted, qty)
        self.markout = 0.0

        self.guard_dir = 0
        self.guard_left = 0

    # ---------- helpers ----------
    @staticmethod
    def _ok(x):
        return x is not None and math.isfinite(x) and x > 0

    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-6) * self.tick, 6)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-6) * self.tick, 6)

    def _limit(self, side, price, qty):
        return {"side": side, "type": "limit",
                "price": round(float(price), 2), "qty": int(qty)}

    def _back(self, k):
        i = max(0, len(self.mids) - 1 - k)
        return self.mids[i]

    # ---------- main entry ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        bb, ba = obs.get("best_bid"), obs.get("best_ask")
        if not (self._ok(bb) and self._ok(ba)) or ba <= bb:
            return []
        bb, ba = float(bb), float(ba)
        mid = 0.5 * (bb + ba)
        spread = ba - bb
        pos = int(obs.get("position", 0))
        tick = self.tick

        # ----- volatility and spread statistics -----
        prev_mid = self.mids[-1] if self.mids else mid
        d2 = (mid - prev_mid) ** 2
        if self.var_fast is None:
            self.var_fast = self.var_slow = tick * tick
            self.ema_slow = mid
            self.avg_spread = spread
        prior_sigma = math.sqrt(max(self.var_slow, (0.3 * tick) ** 2))
        self.var_fast += 0.10 * (d2 - self.var_fast)
        # cap the shock so one jump does not hide a developing fast move
        self.var_slow += 0.015 * (min(d2, 25 * prior_sigma ** 2) - self.var_slow)
        self.ema_slow += 0.03 * (mid - self.ema_slow)
        self.avg_spread += 0.02 * (min(spread, 5 * self.avg_spread) - self.avg_spread)

        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-200:]
        self.n += 1
        t = self.n

        sig_slow = math.sqrt(max(self.var_slow, (0.3 * tick) ** 2))
        sigma = max(sig_slow, math.sqrt(self.var_fast))

        # ----- adverse selection of our own fills -----
        dpos = pos - self.last_pos
        self.last_pos = pos
        if dpos != 0:
            self.fills.append((t, 1 if dpos > 0 else -1, prev_mid, abs(dpos)))
        while self.fills and t - self.fills[0][0] >= 5:
            _, sgn, m0, q = self.fills.pop(0)
            w = 0.04 * min(1.0, q / 10.0)
            self.markout += w * (sgn * (mid - m0) - self.markout)

        # ----- forecast -----
        x = self._features(obs, mid, sig_slow)
        self._learn(t, mid)
        raw = 0.0
        if self.n_obs >= 40:
            ridge = 15.0 * np.eye(self.NF)
            beta = np.linalg.solve(self.A + ridge, self.b)
            raw = float(np.clip(np.dot(beta, x), -3.0, 3.0))
        self.pending.append((t, x, sig_slow, raw, mid))

        skill = 0.0
        if self.n_obs >= 80 and self.pp > 1e-8:
            skill = min(1.0, max(0.0, self.py / (self.pp + 0.01)))
        pred = raw * skill * sig_slow
        cap = 2.0 * max(spread, 2 * tick)
        pred = max(-cap, min(cap, pred))

        # ----- fast-move guard -----
        move = mid - self._back(8)
        z = move / (prior_sigma * math.sqrt(8.0))
        if t > self.WARMUP and abs(z) > 3.5 and abs(move) > 3 * tick:
            self.guard_dir = 1 if z > 0 else -1
            self.guard_left = 6
        elif self.guard_left > 0:
            self.guard_left -= 1
            if self.guard_left == 0:
                self.guard_dir = 0

        orders = []
        buy_cap = self.max_pos - pos
        sell_cap = self.max_pos + pos

        # ----- aggressive orders -----
        half = 0.5 * spread
        buffer = 0.5 * tick + 0.25 * sigma
        normal_spread = spread <= 3.0 * max(self.avg_spread, tick)

        took = 0
        if t > self.WARMUP and normal_spread:
            against = self.guard_dir * pos < 0
            if against and abs(pos) > 15:
                # cut inventory that a fast move is running over
                q = min(self.max_qty, abs(pos))
                took = 1 if pos < 0 else -1
            elif pred > half + buffer and pos < self.soft_pos:
                q = min(self.max_qty, self.soft_pos - pos)
                took = 1
            elif pred < -(half + buffer) and pos > -self.soft_pos:
                q = min(self.max_qty, self.soft_pos + pos)
                took = -1
            elif abs(pos) > 0.8 * self.max_pos and pred * pos <= 0:
                q = self.max_qty
                took = -1 if pos > 0 else 1

            if took > 0:
                q = min(q, buy_cap)
                if q > 0:
                    orders.append(self._limit("buy", ba, q))
                    buy_cap -= q
            elif took < 0:
                q = min(q, sell_cap)
                if q > 0:
                    orders.append(self._limit("sell", bb, q))
                    sell_cap -= q

        # ----- passive quotes -----
        inv = pos / float(self.max_pos)
        risk = max(1.2 * sigma * math.sqrt(self.H), 0.75 * spread, 1.5 * tick)
        reserve = mid + pred - inv * risk

        tox = min(max(0.0, -self.markout) * 0.8,
                  1.5 * max(self.avg_spread, tick))
        edge = max(0.5 * tick, 0.25 * sigma, tox)

        improve = tick if spread > 2.5 * tick else 0.0

        bid = self._floor(reserve - edge)
        ask = self._ceil(reserve + edge)

        # improve further only when the order reduces inventory
        if pos < -10:
            bid = min(bid, self._floor(ba - tick))
        else:
            bid = min(bid, self._floor(bb + improve))
        if pos > 10:
            ask = max(ask, self._ceil(bb + tick))
        else:
            ask = max(ask, self._ceil(ba - improve))

        if ask <= bid:
            if pos > 0:
                bid = self._floor(ask - tick)
            else:
                ask = self._ceil(bid + tick)

        quote_bid = took >= 0
        quote_ask = took <= 0
        if self.guard_dir < 0 and pos >= 0:
            quote_bid = False
        if self.guard_dir > 0 and pos <= 0:
            quote_ask = False

        step = max(1, int(round(0.6 * sigma / tick))) * tick
        levels = 1 if t <= self.WARMUP else 3

        buy_room = min(buy_cap, max(0, self.soft_pos - pos))
        sell_room = min(sell_cap, max(0, self.soft_pos + pos))

        for k in range(levels):
            if quote_bid and buy_room > 0 and len(orders) < self.max_orders:
                q = min(self.max_qty, buy_room)
                p = self._floor(bid - k * step)
                if p > 0:
                    orders.append(self._limit("buy", p, q))
                    buy_room -= q
            if quote_ask and sell_room > 0 and len(orders) < self.max_orders:
                q = min(self.max_qty, sell_room)
                p = self._ceil(ask + k * step)
                orders.append(self._limit("sell", p, q))
                sell_room -= q

        return orders

    # ---------- signal ----------
    def _features(self, obs, mid, sig):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        b1 = float(bids[0][1]) if bids else 0.0
        a1 = float(asks[0][1]) if asks else 0.0
        bt = float(sum(l[1] for l in bids))
        at = float(sum(l[1] for l in asks))
        imb1 = (b1 - a1) / (b1 + a1) if b1 + a1 > 0 else 0.0
        imb5 = (bt - at) / (bt + at) if bt + at > 0 else 0.0

        flow = 0.0
        vols = obs.get("trade_volumes")
        if vols is not None and len(vols) > 0:
            v = np.asarray(vols[-20:], dtype=float)
            w = 0.88 ** np.arange(len(v) - 1, -1, -1)
            den = float(np.dot(w, np.abs(v)))
            if den > 0:
                flow = float(np.dot(w, v)) / den

        r_short = (mid - self._back(3)) / (sig * math.sqrt(3.0))
        r_med = (mid - self._back(15)) / (sig * math.sqrt(15.0))
        dev = (mid - self.ema_slow) / (sig * math.sqrt(30.0))

        x = np.array([imb1, imb5, flow, r_short, r_med, dev], dtype=float)
        x = np.where(np.isfinite(x), x, 0.0)
        return np.clip(x, -3.0, 3.0)

    def _learn(self, t, mid):
        while self.pending and t - self.pending[0][0] >= self.H:
            _, x, sig, raw, m0 = self.pending.pop(0)
            y = max(-6.0, min(6.0, (mid - m0) / sig))
            lam = 0.998
            self.A = lam * self.A + np.outer(x, x)
            self.b = lam * self.b + x * y
            self.n_obs += 1
            if raw != 0.0:
                # out-of-sample check: raw was made before y was known
                self.pp += 0.01 * (raw * raw - self.pp)
                self.py += 0.01 * (raw * y - self.py)
