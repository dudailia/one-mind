import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with an online-learned short-term signal,
    adaptive quote width (based on own fill markouts) and a crash/trend guard."""

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.soft_pos = max(1, int(0.6 * self.max_pos))
        self.levels = 3
        self.horizon = 10
        self.warmup = 15

        self.n = 0
        self.mids = []
        self.ema = None
        self.var_fast = self.tick ** 2
        self.var_slow = self.tick ** 2

        # Recursive least squares for the price signal
        self.k = 4
        self.w = np.zeros(self.k)
        self.P = np.eye(self.k) * 0.02
        self.forget = 0.999
        self.pending = []
        self.cov_py = 0.0
        self.var_p = 0.0
        self.samples = 0

        # Fill quality tracking
        self.last_pos = 0
        self.last_cash = None
        self.fills = []
        self.markout = 0.0
        self.extra_edge = 0.0

        self.guard_dir = 0
        self.guard_left = 0

    # ---------- helpers ----------
    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-6) * self.tick, 6)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-6) * self.tick, 6)

    def _limit(self, side, price, qty):
        return {"side": side, "type": "limit",
                "price": round(float(price), 6), "qty": int(qty)}

    def _features(self, obs, mid, sigma):
        bq = sum(float(l[1]) for l in obs["bids"][:3])
        aq = sum(float(l[1]) for l in obs["asks"][:3])
        imb = (bq - aq) / (bq + aq) if bq + aq > 0 else 0.0

        vols = list(obs.get("trade_volumes") or [])[-12:]
        total = sum(abs(float(v)) for v in vols)
        flow = sum(float(v) for v in vols) / total if total > 0 else 0.0

        m = self.mids
        past = m[-6] if len(m) >= 6 else m[0]
        mom = (mid - past) / (sigma * math.sqrt(5.0))
        dev = (mid - self.ema) / (sigma * 5.0)
        return np.array([
            imb,
            flow,
            max(-3.0, min(3.0, mom)),
            max(-3.0, min(3.0, dev)),
        ])

    def _learn(self, mid):
        while self.pending and self.n - self.pending[0][0] >= self.horizon:
            _, x, m0, s0, p0 = self.pending.pop(0)
            y = max(-6.0, min(6.0, (mid - m0) / s0))

            # Out-of-sample skill of the earlier prediction
            self.cov_py = 0.99 * self.cov_py + 0.01 * p0 * y
            self.var_p = 0.99 * self.var_p + 0.01 * p0 * p0

            Px = self.P @ x
            gain = Px / (self.forget + float(x @ Px))
            self.w = self.w + gain * (y - float(self.w @ x))
            self.P = (self.P - np.outer(gain, Px)) / self.forget
            self.P = 0.5 * (self.P + self.P.T)
            if float(np.trace(self.P)) > 10.0:
                self.P *= 10.0 / float(np.trace(self.P))
            self.samples += 1

    def _track_fills(self, pos, cash, mid):
        if self.last_cash is not None:
            dq = pos - self.last_pos
            if dq != 0:
                price = -(cash - self.last_cash) / dq
                if abs(price - mid) < 0.1 * abs(mid) + 10 * self.tick:
                    self.fills.append((self.n, 1 if dq > 0 else -1, price))
        self.last_pos = pos
        self.last_cash = cash

        while self.fills and self.n - self.fills[0][0] >= self.horizon:
            _, sgn, price = self.fills.pop(0)
            r = sgn * (mid - price) / self.tick
            r = max(-10.0, min(10.0, r))
            self.markout = 0.95 * self.markout + 0.05 * r
            if self.markout < 0:
                self.extra_edge = min(4.0, self.extra_edge + 0.1)
            else:
                self.extra_edge = max(0.0, self.extra_edge - 0.1)
        # Slow decay so that quoting always resumes eventually
        self.extra_edge *= 0.999

    def _update_guard(self, mid, sig_slow):
        m = self.mids
        direction = 0
        for look, mult in ((5, 4.5), (20, 4.0)):
            if len(m) > look:
                move = mid - m[-1 - look]
                limit = max(mult * sig_slow * math.sqrt(look), 4 * self.tick)
                if abs(move) > limit:
                    direction = 1 if move > 0 else -1
                    break
        if direction != 0:
            self.guard_dir = direction
            self.guard_left = 8
        elif self.guard_left > 0:
            self.guard_left -= 1
            if self.guard_left == 0:
                self.guard_dir = 0

    # ---------- main entry ----------
    def on_tick(self, obs: dict) -> list[dict]:
        try:
            return self._decide(obs)
        except Exception:
            return []

    def _decide(self, obs):
        if not obs.get("bids") or not obs.get("asks"):
            return []
        bb = float(obs["best_bid"])
        ba = float(obs["best_ask"])
        mid = float(obs["mid"])
        if not (math.isfinite(bb) and math.isfinite(ba) and math.isfinite(mid)):
            return []
        if ba <= bb:
            return []

        pos = int(obs["position"])
        cash = float(obs["cash"])
        t = self.tick
        self.n += 1

        # Volatility estimates; the slow one is clipped so shocks stand out
        if self.mids:
            d2 = (mid - self.mids[-1]) ** 2
            self.var_fast += 0.10 * (d2 - self.var_fast)
            a = 0.05 if self.n < 60 else 0.01
            self.var_slow += a * (min(d2, 9.0 * self.var_slow) - self.var_slow)
            self.var_slow = max(self.var_slow, (0.2 * t) ** 2)
        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-100:]
        self.ema = mid if self.ema is None else self.ema + 0.04 * (mid - self.ema)

        sig_slow = math.sqrt(self.var_slow)
        sigma = max(sig_slow, math.sqrt(self.var_fast), 0.25 * t)

        self._track_fills(pos, cash, mid)
        self._learn(mid)

        # Signal, shrunk by its realised out-of-sample skill
        x = self._features(obs, mid, sigma)
        raw = max(-4.0, min(4.0, float(self.w @ x)))
        self.pending.append((self.n, x, mid, sigma, raw))
        skill = 0.0
        if self.samples > 50:
            skill = max(0.0, min(1.0, self.cov_py / (self.var_p + 0.01)))
        alpha = skill * raw * sigma

        self._update_guard(mid, sig_slow)
        if self.n < self.warmup:
            return []

        orders = []
        planned_buy = 0
        planned_sell = 0

        # Violent move: exit exposure that is on the wrong side of it
        if self.guard_dir != 0 and pos * self.guard_dir < 0:
            left = min(abs(pos), 3 * self.max_qty)
            while left > 0 and len(orders) < self.max_orders:
                q = min(left, self.max_qty)
                if pos > 0:
                    orders.append(self._limit("sell", bb - 2 * t, q))
                else:
                    orders.append(self._limit("buy", ba + 2 * t, q))
                left -= q
            return orders

        half_spread = 0.5 * (ba - bb)
        inv = pos / float(self.max_pos)

        # Take liquidity only when the proven signal clearly pays for it
        take_cost = half_spread + 0.75 * t + 0.25 * sigma
        if self.samples > 150 and self.guard_dir == 0:
            if alpha > take_cost and pos < self.soft_pos:
                q = min(self.max_qty, self.soft_pos - pos)
                return [self._limit("buy", ba, q)]
            if alpha < -take_cost and pos > -self.soft_pos:
                q = min(self.max_qty, self.soft_pos + pos)
                return [self._limit("sell", bb, q)]

        # Passive quotes around an inventory-adjusted fair value
        reservation = mid + alpha - inv * (1.5 * t + 2.0 * sigma)
        edge = max(0.5 * t, 0.5 * sigma) + self.extra_edge * t
        if self.guard_dir != 0:
            edge += sigma

        bid = self._floor(reservation - edge)
        ask = self._ceil(reservation + edge)

        # Improve the touch by at most one tick and never cross
        bid = min(bid, self._floor(bb + t), self._floor(ba - t))
        ask = max(ask, self._ceil(ba - t), self._ceil(bb + t))

        buy_cap = max(0, self.soft_pos - pos)
        sell_cap = max(0, self.soft_pos + pos)

        # During a violent move only quote to reduce existing inventory
        if self.guard_dir != 0:
            buy_cap = max(0, -pos)
            sell_cap = max(0, pos)

        step = max(1, int(round(0.5 * sigma / t))) * t
        for i in range(self.levels):
            if len(orders) + 2 > self.max_orders:
                break
            qb = min(self.max_qty, buy_cap - planned_buy)
            pb = self._floor(bid - i * step)
            if qb > 0 and pb > 0:
                orders.append(self._limit("buy", pb, qb))
                planned_buy += qb
            qs = min(self.max_qty, sell_cap - planned_sell)
            if qs > 0:
                orders.append(self._limit("sell", self._ceil(ask + i * step), qs))
                planned_sell += qs

        return orders
