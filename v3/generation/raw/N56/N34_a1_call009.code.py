import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with an online short-horizon forecast,
    volatility-scaled quotes and protection against one-way moves."""

    H = 5        # forecast horizon in steps
    NF = 6       # number of features

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.soft = max(self.max_qty, int(0.6 * self.max_pos))

        self.mids = []
        self.feats = []
        self.preds = []

        self.var_fast = None
        self.var_slow = None
        self.spread_avg = None
        self.ema_slow = None

        self.A = np.eye(self.NF) * 60.0
        self.ridge = np.eye(self.NF) * 60.0
        self.b = np.zeros(self.NF)
        self.decay = 0.9985
        self.n = 0
        self.skill_xy = 0.0
        self.skill_xx = 1e-6

    # ---------- helpers ----------
    def _px(self, k):
        return round(k * self.tick, 6)

    @staticmethod
    def _clip(x, lo, hi):
        return max(lo, min(hi, x))

    def _flow(self, vols):
        if not vols:
            return 0.0
        v = np.asarray(vols[-30:], dtype=float)
        w = 0.9 ** np.arange(len(v) - 1, -1, -1)
        den = float(np.sum(w * np.abs(v)))
        return float(np.sum(w * v)) / den if den > 0 else 0.0

    def _update_stats(self, mid, spread):
        if self.var_fast is None:
            seed = max(0.5 * self.tick, 0.25 * spread) ** 2
            self.var_fast = seed
            self.var_slow = seed
            self.spread_avg = spread
            self.ema_slow = mid
        else:
            d2 = (mid - self.mids[-1]) ** 2
            self.var_fast += 0.10 * (d2 - self.var_fast)
            self.var_slow += 0.01 * (min(d2, 9.0 * self.var_slow) - self.var_slow)
            self.spread_avg += 0.02 * (min(spread, 4.0 * self.spread_avg) - self.spread_avg)
            self.ema_slow += 0.01 * (mid - self.ema_slow)
        floor = (0.1 * self.tick) ** 2
        self.var_fast = max(self.var_fast, floor)
        self.var_slow = max(self.var_slow, floor)
        self.mids.append(mid)

    def _ret(self, k):
        if len(self.mids) <= k:
            return 0.0
        return self.mids[-1] - self.mids[-1 - k]

    def _forecast(self, obs, mid, sig):
        """Online ridge regression of the H-step mid change."""
        bids, asks = obs["bids"], obs["asks"]
        q_b, q_a = float(bids[0][1]), float(asks[0][1])
        d_b = sum(float(l[1]) for l in bids[:5])
        d_a = sum(float(l[1]) for l in asks[:5])
        imb1 = (q_b - q_a) / max(q_b + q_a, 1e-9)
        imb5 = (d_b - d_a) / max(d_b + d_a, 1e-9)

        x = np.array([
            imb1,
            imb5,
            self._flow(obs.get("trade_volumes") or []),
            self._clip(self._ret(1) / sig, -3, 3),
            self._clip(self._ret(5) / (sig * math.sqrt(5)), -3, 3),
            self._clip((mid - self.ema_slow) / (sig * 10.0), -3, 3),
        ])

        # Learn from the observation made H steps ago.
        scale = sig * math.sqrt(self.H)
        if len(self.feats) >= self.H:
            x_old = self.feats[-self.H]
            p_old = self.preds[-self.H]
            y = self._clip(self._ret(self.H) / scale, -4, 4)
            self.A = self.decay * self.A + (1 - self.decay) * self.ridge + np.outer(x_old, x_old)
            self.b = self.decay * self.b + x_old * y
            self.skill_xy = 0.995 * self.skill_xy + p_old * y
            self.skill_xx = 0.995 * self.skill_xx + p_old * p_old
            self.n += 1

        beta = np.linalg.solve(self.A, self.b)
        raw = self._clip(float(beta @ x), -1.5, 1.5)
        self.feats.append(x)
        self.preds.append(raw)
        if len(self.feats) > 50:
            self.feats = self.feats[-20:]
            self.preds = self.preds[-20:]

        # Shrink by sample size and by realised out-of-sample skill.
        skill = self._clip(self.skill_xy / (self.skill_xx + 1.0), 0.0, 1.0)
        conf = skill * self.n / (self.n + 150.0)
        return raw * conf * scale

    def _regime(self, mid, sig_slow):
        """Returns (stress direction, inventory target)."""
        if len(self.mids) < 40:
            return 0, 0
        move = self._ret(10)
        limit = max(4.0 * sig_slow * math.sqrt(10), 4 * self.tick)
        stress = 0
        if move < -limit and self._ret(3) < 0:
            stress = -1
        elif move > limit and self._ret(3) > 0:
            stress = 1

        # Modest reversion position once a large dislocation has stabilised.
        target = 0
        window = self.mids[-60:]
        lo, hi = min(window), max(window)
        big = max(12.0 * sig_slow * math.sqrt(10), 15 * self.tick)
        gap = self.ema_slow - mid
        if stress == 0:
            if gap > 0.6 * big and hi - lo > big:
                if mid > lo + 0.1 * (hi - lo) and self._ret(5) > 0:
                    target = 30
            elif -gap > 0.6 * big and hi - lo > big:
                if mid < hi - 0.1 * (hi - lo) and self._ret(5) < 0:
                    target = -30
        limit_t = int(0.3 * self.max_pos)
        return stress, int(self._clip(target, -limit_t, limit_t))

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list[dict]:
        try:
            return self._decide(obs)
        except Exception:
            return []

    def _decide(self, obs):
        if not obs.get("bids") or not obs.get("asks"):
            return []
        bb, ba = float(obs["best_bid"]), float(obs["best_ask"])
        if not (math.isfinite(bb) and math.isfinite(ba)) or ba <= bb:
            return []

        t = self.tick
        mid = 0.5 * (bb + ba)
        spread = ba - bb
        pos = int(obs.get("position", 0))

        self._update_stats(mid, spread)
        if len(self.mids) > 400:
            self.mids = self.mids[-200:]
        sig_slow = math.sqrt(self.var_slow)
        sig = math.sqrt(max(self.var_fast, 0.5 * self.var_slow))

        pred = self._forecast(obs, mid, sig)
        stress, target = self._regime(mid, sig_slow)

        orders = []
        buy_room = max(0, min(self.soft - pos, self.max_pos - pos))
        sell_room = max(0, min(self.soft + pos, self.max_pos + pos))
        allow_buy = allow_sell = True

        # One-way market: do not lean against it, and cut exposed inventory.
        if stress != 0:
            spread_ok = spread <= max(6 * t, 3.0 * self.spread_avg)
            if stress < 0:
                allow_buy = pos < 0
                buy_room = min(buy_room, max(0, -pos))
                if pos > 20 and spread_ok:
                    q = min(self.max_qty, pos)
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(bb, 6), "qty": int(q)})
                    sell_room -= q
                    allow_buy = False
            else:
                allow_sell = pos > 0
                sell_room = min(sell_room, max(0, pos))
                if pos < -20 and spread_ok:
                    q = min(self.max_qty, -pos)
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(ba, 6), "qty": int(q)})
                    buy_room -= q
                    allow_sell = False

        # Cross the spread only when the forecast clearly pays for it.
        elif self.n > 200:
            hurdle = 0.5 * spread + 0.5 * t + 0.25 * sig
            if pred > hurdle and pos < 0.5 * self.soft:
                q = min(self.max_qty, buy_room)
                if q > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(ba, 6), "qty": int(q)})
                    buy_room -= q
                    allow_sell = False
            elif pred < -hurdle and pos > -0.5 * self.soft:
                q = min(self.max_qty, sell_room)
                if q > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(bb, 6), "qty": int(q)})
                    sell_room -= q
                    allow_buy = False

        # Passive quotes around an inventory-adjusted reservation price.
        ratio = self._clip((pos - target) / float(self.soft), -1.5, 1.5)
        skew = 1.5 * ratio * max(t, 0.5 * spread, sig)
        res = mid + pred - skew
        half = max(0.5 * t, 0.25 * spread, 0.6 * sig)

        kb, ka = int(round(bb / t)), int(round(ba / t))
        bid_k = int(math.floor((res - half) / t + 1e-6))
        ask_k = int(math.ceil((res + half) / t - 1e-6))

        # Improve the touch by at most one tick unless unwinding inventory.
        bid_cap = ka - 1 if ratio < -0.5 else min(kb + 1, ka - 1)
        ask_cap = kb + 1 if ratio > 0.5 else max(ka - 1, kb + 1)
        bid_k = min(bid_k, bid_cap)
        ask_k = max(ask_k, ask_cap)
        if bid_k >= ask_k:
            if ratio > 0:
                bid_k = ask_k - 1
            else:
                ask_k = bid_k + 1

        step = max(1, int(round(0.5 * sig / t)))
        for off in (0, step, 3 * step):
            if allow_buy and buy_room > 0 and bid_k - off > 0:
                q = int(min(self.max_qty, buy_room))
                orders.append({"side": "buy", "type": "limit",
                               "price": self._px(bid_k - off), "qty": q})
                buy_room -= q
            if allow_sell and sell_room > 0:
                q = int(min(self.max_qty, sell_room))
                orders.append({"side": "sell", "type": "limit",
                               "price": self._px(ask_k + off), "qty": q})
                sell_room -= q

        return orders[:self.max_orders]
