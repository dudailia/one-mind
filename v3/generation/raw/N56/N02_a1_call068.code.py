import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with an online-learned short-term signal,
    selective liquidity taking and a guard against fast directional moves."""

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.soft_pos = 0.6 * self.max_pos     # passive inventory limit
        self.taker_pos = 0.4 * self.max_pos    # limit for signal-driven taking
        self.stress_pos = 0.2 * self.max_pos   # inventory kept during stress

        # Price state
        self.mids = []
        self.n = 0
        self.var_fast = (1.0 * self.tick) ** 2
        self.var_slow = (1.0 * self.tick) ** 2
        self.ema_mid = None
        self.spread_ema = None

        # Online ridge regression: future mid change (in ticks) on features
        self.h = 5
        self.k = 6
        self.xtx = np.zeros((self.k, self.k))
        self.xty = np.zeros(self.k)
        self.beta = np.zeros(self.k)
        self.decay = 0.998
        self.pending = []   # (features, mid, prediction made at that time)
        self.n_fit = 0

        # Out-of-sample skill of the predictions
        self.s_py = 0.0
        self.s_pp = 0.0
        self.s_yy = 0.0
        self.n_skill = 0

        # Stress state
        self.stress_dir = 0
        self.stress_left = 0

    # ---------- signal ----------

    def _features(self, obs, mid):
        bids, asks = obs["bids"], obs["asks"]
        b1, a1 = float(bids[0][1]), float(asks[0][1])
        imb1 = (b1 - a1) / max(b1 + a1, 1.0)

        wb = sum(float(q) * 0.7 ** i for i, (_, q) in enumerate(bids[:5]))
        wa = sum(float(q) * 0.7 ** i for i, (_, q) in enumerate(asks[:5]))
        imb5 = (wb - wa) / max(wb + wa, 1.0)

        flow = 0.0
        vols = obs.get("trade_volumes")
        if vols is not None and len(vols) > 0:
            v = np.asarray(vols, dtype=float)
            w = 0.9 ** np.arange(len(v) - 1, -1, -1)
            den = float(np.sum(w * np.abs(v)))
            if den > 0:
                flow = float(np.sum(w * v)) / den

        scale = max(math.sqrt(self.var_slow), 0.5 * self.tick)
        r1 = mid - self.mids[-2] if len(self.mids) >= 2 else 0.0
        r8 = mid - self.mids[-9] if len(self.mids) >= 9 else 0.0
        dev = mid - self.ema_mid

        x = np.array([
            imb1,
            imb5,
            flow,
            r1 / scale,
            r8 / (scale * math.sqrt(8.0)),
            dev / (scale * 5.0),
        ])
        return np.clip(np.nan_to_num(x), -4.0, 4.0)

    def _learn(self, mid):
        if len(self.pending) < self.h:
            return
        x, old_mid, pred = self.pending.pop(0)
        y = (mid - old_mid) / self.tick
        cap = 5.0 * math.sqrt(self.var_slow * self.h) / self.tick + 2.0
        y = max(-cap, min(cap, y))

        if self.n_fit >= 60:
            self.s_py = 0.995 * self.s_py + pred * y
            self.s_pp = 0.995 * self.s_pp + pred * pred
            self.s_yy = 0.995 * self.s_yy + y * y
            self.n_skill += 1

        self.xtx = self.decay * self.xtx + np.outer(x, x)
        self.xty = self.decay * self.xty + x * y
        self.n_fit += 1
        if self.n_fit >= 30:
            reg = self.xtx + 10.0 * np.eye(self.k)
            self.beta = np.linalg.solve(reg, self.xty)

    def _skill(self):
        """Returns (shrinkage factor in [0, 1], out-of-sample correlation)."""
        if self.n_skill < 40 or self.s_pp <= 1e-9 or self.s_yy <= 1e-9:
            return 0.0, 0.0
        slope = self.s_py / (self.s_pp + 0.05 * self.s_yy)
        corr = self.s_py / math.sqrt(self.s_pp * self.s_yy)
        return max(0.0, min(1.0, slope)), corr

    # ---------- main ----------

    def on_tick(self, obs: dict) -> list:
        try:
            return self._step(obs)
        except Exception:
            return []

    def _step(self, obs):
        bids, asks = obs.get("bids"), obs.get("asks")
        if not bids or not asks:
            return []
        bb, ba = float(bids[0][0]), float(asks[0][0])
        if not (math.isfinite(bb) and math.isfinite(ba)) or ba <= bb:
            return []

        tick = self.tick
        mid = 0.5 * (bb + ba)
        spread = ba - bb
        pos = int(obs.get("position", 0))

        # Update price state
        if self.mids:
            d2 = (mid - self.mids[-1]) ** 2
            self.var_fast += 0.10 * (d2 - self.var_fast)
            self.var_slow += 0.01 * (min(d2, 9.0 * self.var_slow) - self.var_slow)
            self.var_slow = max(self.var_slow, (0.2 * tick) ** 2)
            self.ema_mid += 0.04 * (mid - self.ema_mid)
            self.spread_ema += 0.02 * (spread - self.spread_ema)
        else:
            self.ema_mid = mid
            self.spread_ema = spread
        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-100:]
        self.n += 1

        sig_fast = math.sqrt(max(self.var_fast, 0.0))
        sig_slow = math.sqrt(self.var_slow)

        # Learn, then predict
        self._learn(mid)
        x = self._features(obs, mid)
        pred = float(np.dot(self.beta, x))
        self.pending.append((x, mid, pred))
        shrink, corr = self._skill()

        prior = 0.15 * spread * float(x[0])
        learned = shrink * pred * tick
        alpha = learned + (1.0 - shrink) * prior
        cap = max(2.0 * tick, 2.0 * sig_slow * math.sqrt(self.h))
        alpha = max(-cap, min(cap, alpha))

        # Detect unusually fast directional moves
        if self.n > 20:
            move = mid - self.mids[-11]
            limit = max(4.0 * max(sig_slow, 0.5 * tick) * math.sqrt(10.0),
                        3.0 * self.spread_ema, 5.0 * tick)
            if abs(move) > limit:
                self.stress_dir = 1 if move > 0 else -1
                self.stress_left = 8
            elif self.stress_left > 0:
                self.stress_left -= 1
                if self.stress_left == 0:
                    self.stress_dir = 0
        stress = self.stress_dir if self.stress_left > 0 else 0

        orders = []
        buy_room = self.max_pos - pos
        sell_room = self.max_pos + pos
        bb_t = int(round(bb / tick))
        ba_t = int(round(ba / tick))

        def add(side, price_ticks, qty):
            nonlocal buy_room, sell_room
            room = buy_room if side == "buy" else sell_room
            qty = int(min(qty, self.max_qty, room))
            if qty <= 0 or price_ticks <= 0 or len(orders) >= self.max_orders:
                return
            orders.append({
                "side": side,
                "type": "limit",
                "price": round(price_ticks * tick, 6),
                "qty": qty,
            })
            if side == "buy":
                buy_room -= qty
            else:
                sell_room -= qty

        # Cut inventory that is on the wrong side of a move still in progress
        took = 0
        if stress != 0 and pos * stress < 0 and abs(pos) > self.stress_pos:
            recent = mid - self.mids[-4]
            if recent * stress > 0:
                q = min(self.max_qty, int(abs(pos) - self.stress_pos))
                if q > 0:
                    if stress < 0:
                        add("sell", bb_t - 1, q)
                        took = -1
                    else:
                        add("buy", ba_t + 1, q)
                        took = 1

        # Take liquidity only when the validated signal exceeds the cost
        if took == 0 and self.n_skill >= 100 and corr > 0.1:
            cost = 0.5 * spread + 0.5 * tick + 0.25 * sig_fast
            if learned > cost and pos < self.taker_pos and stress >= 0:
                q = min(self.max_qty, int(asks[0][1]), int(self.taker_pos - pos))
                if q > 0:
                    add("buy", ba_t, q)
                    took = 1
            elif learned < -cost and pos > -self.taker_pos and stress <= 0:
                q = min(self.max_qty, int(bids[0][1]), int(self.taker_pos + pos))
                if q > 0:
                    add("sell", bb_t, q)
                    took = -1

        # Passive quotes around an inventory-adjusted reservation price
        inv = pos / float(self.max_pos)
        skew = inv * (0.8 * spread + 1.5 * sig_fast + 1.0 * tick)
        res = mid + alpha - skew
        edge = 0.5 * tick + 0.35 * sig_fast
        if stress != 0:
            edge += 0.5 * sig_fast + tick

        bid_t = int(math.floor((res - edge) / tick + 1e-6))
        ask_t = int(math.ceil((res + edge) / tick - 1e-6))

        # Improve the touch by at most one tick and never cross the spread
        bid_t = min(bid_t, bb_t + 1, ba_t - 1)
        ask_t = max(ask_t, ba_t - 1, bb_t + 1)
        if bid_t >= ask_t:
            if pos > 0:
                bid_t = ask_t - 1
            else:
                ask_t = bid_t + 1

        quote_buy = pos < self.soft_pos and took >= 0
        quote_sell = pos > -self.soft_pos and took <= 0
        if stress < 0 and pos >= 0:
            quote_buy = False
        if stress > 0 and pos <= 0:
            quote_sell = False

        # Small size until volatility estimates have settled
        base = self.max_qty if self.n > 20 else max(1, self.max_qty // 2)
        step = max(1, int(round((0.5 * sig_fast + 0.25 * spread) / tick)))

        for lvl in range(3):
            if quote_buy:
                q = base
                if pos >= 0:
                    q = min(q, int(self.soft_pos - pos) - lvl * base)
                elif stress < 0 or lvl > 0:
                    q = min(q, max(0, -pos - lvl * base)) if stress < 0 else q
                add("buy", bid_t - lvl * step, q)
            if quote_sell:
                q = base
                if pos <= 0:
                    q = min(q, int(self.soft_pos + pos) - lvl * base)
                elif stress > 0 or lvl > 0:
                    q = min(q, max(0, pos - lvl * base)) if stress > 0 else q
                add("sell", ask_t + lvl * step, q)

        return orders[: self.max_orders]
