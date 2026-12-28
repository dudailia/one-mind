import math
import numpy as np


class Strategy:
    """
    Adaptive market maker:
      * fair value = depth-weighted mid + online-learned short-horizon forecast
      * inventory-skewed, volatility-scaled passive quotes on several levels
      * aggressive orders only when the forecast clearly exceeds the cost
      * protection against one-sided, abnormally fast moves
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.soft_pos = int(0.6 * self.max_pos)
        self.horizon = 5
        self.warmup = 30
        self.learn_min = 150

        self.mids = []
        self.feats = []
        self.preds = []
        self.count = 0

        self.var_fast = self.tick ** 2
        self.var_slow = self.tick ** 2
        self.ema_slow = None

        # Online ridge regression state
        self.nf = 4
        self.decay = 0.998
        self.A = np.zeros((self.nf, self.nf))
        self.b = np.zeros(self.nf)
        self.ridge = 20.0
        self.n_learn = 0

        # Out-of-sample forecast quality
        self.q_cov = 0.0
        self.q_var = 1e-6

        self.stress_left = 0
        self.stress_dir = 0

    # ---------- helpers ----------

    def _valid(self, x):
        return x is not None and math.isfinite(x) and x > 0

    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-6) * self.tick, 6)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-6) * self.tick, 6)

    def _depth(self, levels):
        total = 0.0
        for i, lv in enumerate(levels[:3]):
            total += float(lv[1]) * (0.5 ** i)
        return total

    def _flow(self, volumes):
        if not volumes:
            return 0.0
        v = np.asarray(volumes[-20:], dtype=float)
        w = 0.88 ** np.arange(len(v) - 1, -1, -1)
        den = float(np.sum(w * np.abs(v)))
        if den <= 0:
            return 0.0
        return float(np.sum(w * v)) / den

    def _limit(self, side, price, qty):
        return {"side": side, "type": "limit",
                "price": float(round(price, 6)), "qty": int(qty)}

    # ---------- state updates ----------

    def _update_vol(self, mid):
        if self.mids:
            d2 = (mid - self.mids[-1]) ** 2
            self.var_fast += 0.15 * (d2 - self.var_fast)
            if self.count < self.warmup:
                self.var_slow += 0.1 * (d2 - self.var_slow)
            else:
                # Clamp outliers so a shock does not redefine "normal"
                capped = min(d2, 16.0 * self.var_slow + self.tick ** 2)
                self.var_slow += 0.01 * (capped - self.var_slow)
        self.var_slow = max(self.var_slow, (0.2 * self.tick) ** 2)
        self.var_fast = max(self.var_fast, (0.1 * self.tick) ** 2)

        if self.ema_slow is None:
            self.ema_slow = mid
        else:
            self.ema_slow += 0.03 * (mid - self.ema_slow)

    def _learn(self, mid, scale):
        h = self.horizon
        if len(self.feats) < h or len(self.mids) < h:
            return
        x = self.feats[-h]
        y = (mid - self.mids[-h]) / scale
        y = max(-4.0, min(4.0, y))
        old_pred = self.preds[-h]
        if old_pred is not None:
            self.q_cov = 0.99 * self.q_cov + 0.01 * old_pred * y
            self.q_var = 0.99 * self.q_var + 0.01 * old_pred * old_pred
        self.A = self.decay * self.A + np.outer(x, x)
        self.b = self.decay * self.b + x * y
        self.n_learn += 1

    def _predict(self, x):
        if self.n_learn < 50:
            return None
        try:
            beta = np.linalg.solve(self.A + self.ridge * np.eye(self.nf), self.b)
        except np.linalg.LinAlgError:
            return None
        p = float(np.dot(beta, x))
        if not math.isfinite(p):
            return None
        return max(-2.0, min(2.0, p))

    def _update_stress(self, mid, flow):
        if self.count < self.warmup or len(self.mids) < 10:
            return
        move = mid - self.mids[-10]
        slow = math.sqrt(self.var_slow)
        threshold = max(4.0 * slow * math.sqrt(10.0), 5.0 * self.tick)
        fast_vol = self.var_fast > 4.0 * self.var_slow
        if abs(move) > threshold and fast_vol:
            direction = 1 if move > 0 else -1
            if flow * direction > -0.2:
                self.stress_dir = direction
                self.stress_left = 8
                return
        if self.stress_left > 0:
            self.stress_left -= 1
            if self.stress_left == 0:
                self.stress_dir = 0

    # ---------- main ----------

    def on_tick(self, obs: dict) -> list[dict]:
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")
        pos = int(obs.get("position", 0) or 0)

        if not (self._valid(bb) and self._valid(ba) and self._valid(mid)):
            return []
        if ba <= bb or not bids or not asks:
            return []

        bb, ba, mid = float(bb), float(ba), float(mid)
        tick = self.tick
        spread = ba - bb

        # --- signals ---
        self._update_vol(mid)
        slow = math.sqrt(self.var_slow)
        sigma = math.sqrt(max(self.var_slow, self.var_fast))
        scale = max(slow * math.sqrt(self.horizon), 0.5 * tick)

        self._learn(mid, scale)

        db = self._depth(bids)
        da = self._depth(asks)
        imb = (db - da) / (db + da) if db + da > 0 else 0.0
        flow = self._flow(obs.get("trade_volumes") or [])
        mom = 0.0
        if len(self.mids) >= 5:
            mom = max(-3.0, min(3.0, (mid - self.mids[-5]) / scale))
        dev = max(-3.0, min(3.0, (self.ema_slow - mid) / (2.0 * scale)))
        x = np.array([imb, flow, mom, dev], dtype=float)

        pred = self._predict(x)
        self._update_stress(mid, flow)

        self.mids.append(mid)
        self.feats.append(x)
        self.preds.append(pred)
        self.count += 1
        if len(self.mids) > 200:
            self.mids = self.mids[-60:]
            self.feats = self.feats[-60:]
            self.preds = self.preds[-60:]

        if self.count < self.warmup:
            return []

        # --- fair value ---
        conf = 0.0
        if pred is not None and self.n_learn >= self.learn_min:
            conf = max(0.0, min(1.0, self.q_cov / (self.q_var + 1e-4)))
        alpha = conf * pred * scale if pred is not None else 0.0
        prior = 0.15 * imb * min(spread, 4.0 * tick)
        fair = mid + alpha + (1.0 - conf) * prior

        # --- inventory skew ---
        inv = pos / float(self.max_pos)
        skew = inv * (2.5 * tick + 1.5 * sigma * math.sqrt(self.horizon))
        reserve = fair - skew
        edge = 0.5 * tick + 0.35 * sigma

        orders = []
        buy_room = max(0, self.soft_pos - pos)
        sell_room = max(0, self.soft_pos + pos)
        allow_buy = True
        allow_sell = True
        stressed = self.stress_left > 0

        if stressed:
            if self.stress_dir < 0:
                allow_buy = pos < 0
                buy_room = max(0, -pos)
            else:
                allow_sell = pos > 0
                sell_room = max(0, pos)

        # --- aggressive orders ---
        half = 0.5 * spread
        take_side = None
        take_qty = 0
        take_cost = half + tick + 0.25 * sigma

        if stressed and pos * self.stress_dir < 0 and abs(pos) > 10:
            # Inventory is on the wrong side of a violent move: cut it down
            if spread <= max(6.0 * tick, 4.0 * sigma):
                take_side = "buy" if pos < 0 else "sell"
                take_qty = min(2 * self.max_qty, abs(pos) - 10)
        elif conf > 0.3 and alpha - 0.5 * skew > take_cost and allow_buy:
            take_side = "buy"
            take_qty = min(self.max_qty, buy_room)
        elif conf > 0.3 and -alpha + 0.5 * skew > take_cost and allow_sell:
            take_side = "sell"
            take_qty = min(self.max_qty, sell_room)

        if take_side is not None and take_qty > 0:
            price = ba + tick if take_side == "buy" else bb - tick
            left = int(take_qty)
            while left > 0 and len(orders) < 3:
                q = min(left, self.max_qty)
                if price > 0:
                    orders.append(self._limit(take_side, price, q))
                left -= q
            # Avoid trading against our own passive quotes
            if take_side == "buy":
                allow_sell = False
                buy_room = max(0, buy_room - take_qty)
            else:
                allow_buy = False
                sell_room = max(0, sell_room - take_qty)

        # --- passive quotes ---
        improve = tick if spread >= 3.0 * tick - 1e-9 else 0.0
        step = max(1, int(round(0.7 * sigma / tick))) * tick

        bid_px = min(self._floor(reserve - edge), bb + improve, ba - tick)
        ask_px = max(self._ceil(reserve + edge), ba - improve, bb + tick)
        bid_px = self._floor(bid_px)
        ask_px = self._ceil(ask_px)

        for lvl in range(3):
            if allow_buy and buy_room > 0 and len(orders) < self.max_orders:
                q = min(self.max_qty, buy_room)
                p = bid_px - lvl * step
                if p > 0:
                    orders.append(self._limit("buy", p, q))
                    buy_room -= q
            if allow_sell and sell_room > 0 and len(orders) < self.max_orders:
                q = min(self.max_qty, sell_room)
                p = ask_px + lvl * step
                orders.append(self._limit("sell", p, q))
                sell_room -= q

        return orders[: self.max_orders]
