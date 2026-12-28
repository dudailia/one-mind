import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with an online-learned short-term forecast,
    volatility-scaled quoting and protection against one-sided moves."""

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.soft_pos = max(1, int(0.7 * self.max_pos))
        self.take_pos = max(1, int(0.5 * self.max_pos))

        # Market state
        self.mids = []
        self.var_fast = self.tick ** 2
        self.var_slow = self.tick ** 2
        self.ema_slow = None
        self.spread_avg = None
        self.n = 0

        # Online ridge regression for the mid change over the next few steps
        self.h = 5
        self.k = 6
        self.A = np.zeros((self.k, self.k))
        self.b = np.zeros(self.k)
        self.ridge = 25.0 * np.eye(self.k)
        self.forget = 0.999
        self.pending = []
        self.n_obs = 0
        self.e_py = 0.0
        self.e_pp = 0.0

        # Stress state
        self.stress_dir = 0
        self.stress_left = 0

    def on_tick(self, obs: dict) -> list[dict]:
        try:
            return self._step(obs)
        except Exception:
            return []

    @staticmethod
    def _clip(x, lo, hi):
        return max(lo, min(hi, x))

    @staticmethod
    def _valid(x):
        return x is not None and math.isfinite(x) and x > 0

    def _features(self, obs, mid, sigma):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        b1 = float(bids[0][1]) if bids else 0.0
        a1 = float(asks[0][1]) if asks else 0.0
        imb1 = (b1 - a1) / (b1 + a1) if b1 + a1 > 0 else 0.0

        bs = sum(float(q) * 0.7 ** i for i, (_, q) in enumerate(bids))
        as_ = sum(float(q) * 0.7 ** i for i, (_, q) in enumerate(asks))
        imb5 = (bs - as_) / (bs + as_) if bs + as_ > 0 else 0.0

        num, den, w = 0.0, 0.0, 1.0
        for v in reversed(list(obs.get("trade_volumes") or [])[-30:]):
            num += w * float(v)
            den += w * abs(float(v))
            w *= 0.88
        flow = num / den if den > 0 else 0.0

        m = self.mids
        r1 = (mid - m[-2]) / sigma if len(m) >= 2 else 0.0
        r5 = (mid - m[-6]) / (sigma * math.sqrt(5)) if len(m) >= 6 else 0.0
        dev = (mid - self.ema_slow) / (sigma * 7.0)

        return np.array([
            imb1,
            imb5,
            flow,
            self._clip(r1, -3.0, 3.0),
            self._clip(r5, -3.0, 3.0),
            self._clip(dev, -3.0, 3.0),
        ])

    def _learn(self, mid):
        while self.pending and self.n - self.pending[0][0] >= self.h:
            _, x, m0, s0, p = self.pending.pop(0)
            y = self._clip((mid - m0) / s0, -6.0, 6.0)
            # Out-of-sample calibration of earlier predictions
            self.e_py = 0.995 * self.e_py + 0.005 * p * y
            self.e_pp = 0.995 * self.e_pp + 0.005 * p * p
            self.A = self.forget * self.A + np.outer(x, x)
            self.b = self.forget * self.b + x * y
            self.n_obs += 1

    def _step(self, obs):
        tick = self.tick
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._valid(bb) or not self._valid(ba) or ba <= bb:
            return []

        bb, ba = float(bb), float(ba)
        mid = 0.5 * (bb + ba)
        spread = ba - bb
        pos = int(round(float(obs.get("position", 0))))

        # ---------- Update market state ----------
        self.n += 1
        if self.mids:
            d = mid - self.mids[-1]
            self.var_fast += 0.06 * (d * d - self.var_fast)
            lim = 4.0 * math.sqrt(self.var_slow)
            dc = self._clip(d, -lim, lim)
            rate = max(0.01, 1.0 / (self.n + 5.0))
            self.var_slow += rate * (dc * dc - self.var_slow)
        self.var_fast = max(self.var_fast, (0.2 * tick) ** 2)
        self.var_slow = max(self.var_slow, (0.2 * tick) ** 2)

        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-100:]

        if self.ema_slow is None:
            self.ema_slow = mid
            self.spread_avg = spread
        else:
            self.ema_slow += 0.02 * (mid - self.ema_slow)
            capped = min(spread, 3.0 * self.spread_avg)
            self.spread_avg += 0.02 * (capped - self.spread_avg)

        sig_fast = math.sqrt(self.var_fast)
        sig_slow = math.sqrt(self.var_slow)
        sigma = max(sig_fast, 0.7 * sig_slow)

        # ---------- Forecast ----------
        self._learn(mid)
        x = self._features(obs, mid, sigma)

        pred = 0.0
        if self.n_obs >= 40:
            beta = np.linalg.solve(self.A + self.ridge, self.b)
            pred = self._clip(float(np.dot(beta, x)), -3.0, 3.0)
        self.pending.append((self.n, x, mid, sigma, pred))

        skill = 0.0
        if self.n_obs >= 100 and self.e_pp > 1e-9:
            skill = self._clip(self.e_py / self.e_pp, 0.0, 1.0)

        learned = skill * pred * sigma
        prior_w = 100.0 / (100.0 + self.n_obs)
        prior = prior_w * 0.2 * min(spread, 4.0 * tick) * float(x[0])
        alpha = learned + prior

        # ---------- Stress detection ----------
        if len(self.mids) > 30:
            z = (mid - self.mids[-11]) / (sig_slow * math.sqrt(10.0))
            big_move = abs(mid - self.mids[-11]) > 4.0 * tick
            if abs(z) > 3.5 and big_move:
                self.stress_dir = 1 if z > 0 else -1
                self.stress_left = 8
            elif self.stress_left > 0:
                self.stress_left -= 1
                if self.stress_left == 0:
                    self.stress_dir = 0

        orders = []
        bb_t = int(round(bb / tick))
        ba_t = int(round(ba / tick))
        spr_t = max(1, ba_t - bb_t)

        # ---------- Cut inventory caught on the wrong side of a fast move ----------
        if self.stress_dir != 0 and pos * self.stress_dir < 0:
            side = "sell" if pos > 0 else "buy"
            remaining = abs(pos)
            if spread <= 3.0 * self.spread_avg + tick:
                px_t = bb_t if side == "sell" else ba_t
            elif side == "sell":
                px_t = max(bb_t + 1, ba_t - 1)
            else:
                px_t = min(ba_t - 1, bb_t + 1)
            for _ in range(3):
                q = min(self.max_qty, remaining)
                if q <= 0:
                    break
                self._add(orders, side, px_t, q)
                remaining -= q
            return orders[: self.max_orders]

        # ---------- Take liquidity only on a strong, validated forecast ----------
        took = 0
        if self.n_obs > 300 and skill > 0.4:
            hurdle = 0.5 * spread + 0.5 * tick + 0.3 * sigma
            if learned > hurdle and pos < self.take_pos:
                q = min(self.max_qty, self.take_pos - pos)
                self._add(orders, "buy", ba_t, q)
                took = 1
            elif learned < -hurdle and pos > -self.take_pos:
                q = min(self.max_qty, self.take_pos + pos)
                self._add(orders, "sell", bb_t, q)
                took = -1

        # ---------- Passive quotes ----------
        inv = pos / float(self.max_pos)
        skew = inv * (0.6 * min(spread, 6.0 * tick) + 2.0 * sigma + 0.5 * tick)
        reserve = mid + alpha - skew

        vol_ratio = self._clip(sig_fast / sig_slow, 1.0, 3.0)
        half = max(0.5 * tick, 0.2 * spread, 0.35 * sigma * vol_ratio)

        raw_bid = int(math.floor((reserve - half) / tick + 0.3))
        raw_ask = int(math.ceil((reserve + half) / tick - 0.3))

        improve_bid = 1 if spr_t >= 3 or (spr_t == 2 and inv < -0.3) else 0
        improve_ask = 1 if spr_t >= 3 or (spr_t == 2 and inv > 0.3) else 0

        bid_t = min(raw_bid, bb_t + improve_bid, ba_t - 1)
        ask_t = max(raw_ask, ba_t - improve_ask, bb_t + 1)
        if bid_t >= ask_t:
            if pos > 0:
                bid_t = ask_t - 1
            else:
                ask_t = bid_t + 1

        s_t = sigma / tick
        off1 = max(1, int(round(0.7 * s_t)))
        off2 = max(off1 + 1, int(round(1.6 * s_t)))
        offsets = (0, off1, off2)

        quote_bid = took >= 0 and self.stress_dir >= 0
        quote_ask = took <= 0 and self.stress_dir <= 0

        if quote_bid:
            room = self.soft_pos - pos - (self.max_qty if took > 0 else 0)
            for off in offsets:
                q = min(self.max_qty, room)
                if q <= 0:
                    break
                self._add(orders, "buy", bid_t - off, q)
                room -= q

        if quote_ask:
            room = self.soft_pos + pos - (self.max_qty if took < 0 else 0)
            for off in offsets:
                q = min(self.max_qty, room)
                if q <= 0:
                    break
                self._add(orders, "sell", ask_t + off, q)
                room -= q

        return orders[: self.max_orders]

    def _add(self, orders, side, price_ticks, qty):
        qty = int(qty)
        if qty <= 0 or price_ticks <= 0:
            return
        orders.append({
            "side": side,
            "type": "limit",
            "price": round(price_ticks * self.tick, 6),
            "qty": qty,
        })
