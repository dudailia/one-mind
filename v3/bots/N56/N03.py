import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with an online-learned short-term
    price forecast and protection against sudden one-sided moves."""

    H = 10          # forecast horizon in steps
    WARMUP = 20     # steps to observe before quoting
    NF = 4          # number of forecast features

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.n = 0
        self.mids = []
        self.var_fast = None
        self.var_slow = None
        self.ema = None
        self.avg_spread = None

        # Recursive least squares state
        self.w = np.zeros(self.NF)
        self.P = np.eye(self.NF) / 50.0
        self.lam = 0.9995
        self.pending = []
        self.sum_py = 0.0
        self.sum_pp = 1.0
        self.sum_yy = 1.0
        self.n_learn = 0

        self.shock_dir = 0
        self.shock_left = 0

    # ---------- helpers ----------
    @staticmethod
    def _valid(x):
        return x is not None and math.isfinite(x) and x > 0

    def _limit(self, side, k, qty):
        return {
            "side": side,
            "type": "limit",
            "price": round(k * self.tick, 6),
            "qty": int(qty),
        }

    def _microprice(self, obs, bid, ask, mid):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        if not bids or not asks:
            return mid
        weights = (1.0, 0.5, 0.25)
        qb = sum(w * abs(float(l[1])) for w, l in zip(weights, bids))
        qa = sum(w * abs(float(l[1])) for w, l in zip(weights, asks))
        if qb + qa <= 0:
            return mid
        imb = (qb - qa) / (qb + qa)
        half = min(0.5 * (ask - bid), 2.0 * self.tick)
        return mid + 0.5 * imb * half

    @staticmethod
    def _flow(obs):
        vols = obs.get("trade_volumes") or []
        if len(vols) == 0:
            return 0.0
        v = np.asarray(vols[-30:], dtype=float)
        decay = 0.9 ** np.arange(len(v) - 1, -1, -1)
        den = float(np.sum(np.abs(v) * decay))
        if den <= 0:
            return 0.0
        return float(np.sum(v * decay)) / den

    def _update_stats(self, mid, spread):
        t2 = self.tick * self.tick
        if self.var_fast is None:
            self.var_fast = t2
            self.var_slow = t2
            self.ema = mid
            self.avg_spread = spread
        else:
            d2 = (mid - self.mids[-1]) ** 2
            a_slow = max(0.005, 1.0 / (self.n + 2.0))
            self.var_fast += 0.06 * (d2 - self.var_fast)
            capped = min(d2, 16.0 * max(self.var_slow, 0.25 * t2))
            self.var_slow += a_slow * (capped - self.var_slow)
            self.ema += 0.03 * (mid - self.ema)
            capped_s = min(spread, 4.0 * self.avg_spread + self.tick)
            self.avg_spread += max(0.01, a_slow) * (capped_s - self.avg_spread)
        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-100:]

    def _learn(self, mid):
        while self.pending and self.n - self.pending[0][0] >= self.H:
            _, x, m0, scale, p = self.pending.pop(0)
            y = max(-4.0, min(4.0, (mid - m0) / scale))
            # Out-of-sample forecast quality
            g = 0.997
            self.sum_py = g * self.sum_py + p * y
            self.sum_pp = g * self.sum_pp + p * p
            self.sum_yy = g * self.sum_yy + y * y
            # Weight update
            Px = self.P @ x
            k = Px / (self.lam + float(x @ Px))
            self.w = self.w + k * (y - float(self.w @ x))
            self.P = (self.P - np.outer(k, Px)) / self.lam
            self.P = 0.5 * (self.P + self.P.T)
            tr = float(np.trace(self.P))
            if tr > 1.0:
                self.P *= 1.0 / tr
            self.n_learn += 1

    def _forecast(self, mid, micro, flow, sig):
        scale = sig * math.sqrt(self.H)
        back = self.mids[-6] if len(self.mids) >= 6 else self.mids[0]
        x = np.array([
            (micro - mid) / (0.5 * self.tick),
            2.0 * flow,
            (mid - back) / (sig * math.sqrt(5.0)),
            (mid - self.ema) / (sig * 4.0),
        ])
        x = np.clip(x, -4.0, 4.0)
        p = float(np.clip(self.w @ x, -2.0, 2.0))
        self.pending.append((self.n, x, mid, scale, p))

        if self.n_learn < 60:
            return 0.0, 0.0
        slope = max(0.0, min(1.0, self.sum_py / (self.sum_pp + 1e-9)))
        corr = self.sum_py / math.sqrt(self.sum_pp * self.sum_yy + 1e-12)
        return slope * p * scale, corr

    def _update_shock(self, mid, sig_slow):
        if self.shock_left > 0:
            self.shock_left -= 1
            if self.shock_left == 0:
                self.shock_dir = 0
        for lag in (3, 10):
            if len(self.mids) > lag:
                move = mid - self.mids[-1 - lag]
                limit = max(3.5 * sig_slow * math.sqrt(lag), 4.0 * self.tick)
                if abs(move) > limit:
                    self.shock_dir = 1 if move > 0 else -1
                    self.shock_left = 12
                    break

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._step(obs)
        except Exception:
            return []

    def _step(self, obs):
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        if not self._valid(bid) or not self._valid(ask) or ask <= bid:
            return []
        bid, ask = float(bid), float(ask)
        mid = 0.5 * (bid + ask)
        spread = ask - bid
        pos = int(obs.get("position", 0))
        tick = self.tick

        self._update_stats(mid, spread)
        self.n += 1
        self._learn(mid)

        sig_fast = math.sqrt(max(self.var_fast, 0.0))
        sig_slow = max(math.sqrt(max(self.var_slow, 0.0)), 0.3 * tick)
        sig = max(sig_fast, sig_slow)

        micro = self._microprice(obs, bid, ask, mid)
        flow = self._flow(obs)
        pred, corr = self._forecast(mid, micro, flow, sig_slow)
        self._update_shock(mid, sig_slow)

        if self.n < self.WARMUP:
            return []

        kb = int(round(bid / tick))
        ka = int(round(ask / tick))
        room_buy = max(0, self.max_pos - pos)
        room_sell = max(0, self.max_pos + pos)
        orders = []
        allow_buy = True
        allow_sell = True

        # 1. Sudden move: stop leaning against it, cut losing inventory
        if self.shock_dir != 0:
            if self.shock_dir < 0:
                allow_buy = pos < 0
            else:
                allow_sell = pos > 0

            wrong_way = pos * self.shock_dir < 0
            book_ok = spread <= 3.0 * self.avg_spread + 2.0 * tick
            if wrong_way and book_ok and abs(pos) > 10:
                left = min(abs(pos), 3 * self.max_qty)
                while left > 0:
                    q = min(left, self.max_qty)
                    if pos > 0:
                        orders.append(self._limit("sell", kb - 1, q))
                    else:
                        orders.append(self._limit("buy", ka + 1, q))
                    left -= q
                return orders[:self.max_orders]

        # 2. Take liquidity only when a proven forecast covers the cost
        elif self.n_learn > 200 and corr > 0.12:
            cost = 0.5 * spread + 0.5 * tick + 0.25 * sig
            soft = int(0.6 * self.max_pos)
            if pred > cost and pos < soft:
                q = min(self.max_qty, room_buy, soft - pos)
                if q > 0:
                    orders.append(self._limit("buy", ka, q))
                    room_buy -= q
                    allow_sell = False
            elif pred < -cost and pos > -soft:
                q = min(self.max_qty, room_sell, soft + pos)
                if q > 0:
                    orders.append(self._limit("sell", kb, q))
                    room_sell -= q
                    allow_buy = False

        # 3. Passive quotes around an inventory-adjusted fair value
        if self.n_learn >= 60:
            fair = mid + 0.5 * (micro - mid) + pred
        else:
            fair = micro + 0.25 * flow * tick
        inv = pos / float(max(1, self.max_pos))
        skew = inv * (1.5 * tick + 1.5 * sig + 0.25 * self.avg_spread)
        reserve = fair - skew
        edge = 0.5 * tick + 0.25 * sig
        if self.shock_dir != 0:
            edge += 0.5 * sig

        k_buy = int(math.floor((reserve - edge) / tick + 1e-6))
        k_sell = int(math.ceil((reserve + edge) / tick - 1e-6))

        # Improve the touch by at most one tick and never cross
        k_buy = min(k_buy, kb + 1, ka - 1)
        k_sell = max(k_sell, ka - 1, kb + 1)

        step = max(1, int(round(0.75 * sig / tick)))

        if allow_buy:
            cap = room_buy
            if self.shock_dir < 0:
                cap = min(cap, max(0, -pos))
            for i in range(2):
                q = min(self.max_qty, cap)
                price_k = k_buy - i * step
                if q <= 0 or price_k <= 0:
                    break
                orders.append(self._limit("buy", price_k, q))
                cap -= q

        if allow_sell:
            cap = room_sell
            if self.shock_dir > 0:
                cap = min(cap, max(0, pos))
            for i in range(2):
                q = min(self.max_qty, cap)
                if q <= 0:
                    break
                orders.append(self._limit("sell", k_sell + i * step, q))
                cap -= q

        return orders[:self.max_orders]
