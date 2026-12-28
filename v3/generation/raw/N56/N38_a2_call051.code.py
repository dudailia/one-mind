import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with an online-learned short-term forecast,
    markout-based edge adaptation and a protective mode for violent moves."""

    H = 5          # forecast / markout horizon in steps
    NF = 6         # number of features

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.soft_pos = 0.7 * self.max_pos

        # Price state
        self.mids = []
        self.n = 0
        self.var_fast = (1.0 * self.tick) ** 2
        self.var_slow = (1.0 * self.tick) ** 2
        self.ema_fast = None
        self.ema_slow = None

        # Online ridge regression (recursive least squares)
        self.w = np.zeros(self.NF)
        self.P = np.eye(self.NF) * 0.02
        self.forget = 0.9995
        self.pending = []      # (features, mid, vol, raw prediction)
        self.cov_py = 0.0
        self.var_p = 0.0
        self.n_learn = 0

        # Fill quality tracking
        self.prev_pos = 0
        self.prev_cash = None
        self.fills = []        # (step index, signed qty, fill price)
        self.markout = 0.0
        self.edge_adj = 0.0

        # Shock state
        self.shock_dir = 0
        self.shock_timer = 0

        # Per-step order building state
        self.orders = []
        self.buy_room = 0
        self.sell_room = 0

    # ---------- helpers ----------

    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-6) * self.tick, 6)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-6) * self.tick, 6)

    def _ok(self, x):
        return x is not None and math.isfinite(x) and x > 0

    def _add(self, side, price, qty):
        room = self.buy_room if side == "buy" else self.sell_room
        q = int(min(qty, self.max_qty, room))
        if q <= 0 or price <= 0 or len(self.orders) >= self.max_orders:
            return
        self.orders.append({"side": side, "type": "limit",
                            "price": float(round(price, 6)), "qty": q})
        if side == "buy":
            self.buy_room -= q
        else:
            self.sell_room -= q

    def _update_prices(self, mid):
        if self.mids:
            r = mid - self.mids[-1]
            slow_sd = math.sqrt(self.var_slow)
            cap = 4.0 * max(slow_sd, 0.5 * self.tick)
            r_slow = max(-cap, min(cap, r))
            warm = self.n < 50
            a_slow = 0.05 if warm else 0.005
            self.var_fast += 0.10 * (r * r - self.var_fast)
            self.var_slow += a_slow * (r_slow * r_slow - self.var_slow)
            self.ema_fast += 0.20 * (mid - self.ema_fast)
            self.ema_slow += 0.03 * (mid - self.ema_slow)
        else:
            self.ema_fast = mid
            self.ema_slow = mid
        self.mids.append(mid)
        if len(self.mids) > 200:
            del self.mids[:100]

    def _update_fills(self, mid, pos, cash):
        if self.prev_cash is not None:
            dq = pos - self.prev_pos
            if dq != 0:
                price = -(cash - self.prev_cash) / dq
                if math.isfinite(price) and abs(price - mid) < 0.2 * mid:
                    self.fills.append((self.n, dq, price))
        self.prev_pos = pos
        self.prev_cash = cash

        while self.fills and self.n - self.fills[0][0] >= self.H:
            _, dq, price = self.fills.pop(0)
            m = (mid - price) * (1.0 if dq > 0 else -1.0)
            lim = 20.0 * self.tick
            m = max(-lim, min(lim, m))
            self.markout += 0.05 * (m - self.markout)
            if self.markout < 0.0:
                self.edge_adj += 0.10 * self.tick
            elif self.markout > 0.4 * self.tick:
                self.edge_adj -= 0.05 * self.tick
        self.edge_adj -= 0.003 * self.tick
        self.edge_adj = max(0.0, min(6.0 * self.tick, self.edge_adj))

    def _features(self, obs, mid, vol):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        qb = float(bids[0][1]) if bids else 0.0
        qa = float(asks[0][1]) if asks else 0.0
        top = (qb - qa) / (qb + qa) if qb + qa > 0 else 0.0
        db = float(sum(level[1] for level in bids))
        da = float(sum(level[1] for level in asks))
        deep = (db - da) / (db + da) if db + da > 0 else 0.0

        vols = obs.get("trade_volumes")
        flow = 0.0
        if vols is not None and len(vols) > 0:
            v = np.asarray(vols, dtype=float)
            wts = 0.88 ** np.arange(len(v) - 1, -1, -1)
            den = float(np.sum(wts * np.abs(v)))
            if den > 0:
                flow = float(np.sum(wts * v)) / den

        last = mid - self.mids[-2] if len(self.mids) > 1 else 0.0
        x = np.array([
            top,
            deep,
            flow,
            last / vol,
            (mid - self.ema_fast) / (2.0 * vol),
            (mid - self.ema_slow) / (5.0 * vol),
        ])
        return np.clip(np.nan_to_num(x), -3.0, 3.0)

    def _learn(self, mid):
        if len(self.pending) < self.H:
            return
        x, m0, v0, p0 = self.pending.pop(0)
        y = max(-6.0, min(6.0, (mid - m0) / v0))

        # Out-of-sample calibration of earlier predictions
        self.cov_py += 0.005 * (p0 * y - self.cov_py)
        self.var_p += 0.005 * (p0 * p0 - self.var_p)

        Px = np.dot(self.P, x)
        k = Px / (self.forget + float(np.dot(x, Px)))
        self.w = self.w + k * (y - float(np.dot(self.w, x)))
        self.P = (self.P - np.outer(k, Px)) / self.forget
        self.P = 0.5 * (self.P + self.P.T)
        tr = float(np.trace(self.P))
        if tr > 0.2:
            self.P = self.P * (0.2 / tr)
        self.n_learn += 1

    def _update_shock(self, mid, slow_sd):
        look = min(15, len(self.mids) - 1)
        if look < 5 or self.n < 30:
            return
        move = mid - self.mids[-1 - look]
        base = max(slow_sd, 0.5 * self.tick) * math.sqrt(look)
        z = move / base
        if abs(z) > 4.0 and abs(move) > 5.0 * self.tick:
            self.shock_dir = 1 if z > 0 else -1
            self.shock_timer = 8
        elif self.shock_timer > 0:
            self.shock_timer -= 1
            if self.shock_timer == 0:
                self.shock_dir = 0

    # ---------- main ----------

    def on_tick(self, obs: dict) -> list[dict]:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        self.orders = []

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")
        if not (self._ok(bb) and self._ok(ba) and self._ok(mid)) or ba <= bb:
            return []

        tick = self.tick
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        spread = ba - bb

        self._update_prices(mid)
        self._update_fills(mid, pos, cash)

        slow_sd = math.sqrt(self.var_slow)
        fast_sd = math.sqrt(self.var_fast)
        vol = max(slow_sd, 0.3 * tick)
        risk_vol = max(vol, fast_sd)

        # Forecast, scaled by how well past forecasts have worked
        self._learn(mid)
        x = self._features(obs, mid, vol)
        raw = max(-3.0, min(3.0, float(np.dot(self.w, x))))
        self.pending.append((x, mid, vol, raw))
        skill = 0.0
        if self.n_learn > 60:
            skill = self.cov_py / (self.var_p + 1e-3)
            skill = max(0.0, min(1.0, skill))
        alpha = skill * raw * vol

        self._update_shock(mid, slow_sd)
        self.n += 1

        if self.n < 10:
            return []

        self.buy_room = self.max_pos - pos
        self.sell_room = self.max_pos + pos

        shock = self.shock_dir if self.shock_timer > 0 else 0

        # In a violent move, cut inventory that is on the wrong side
        if shock != 0 and pos * shock < 0:
            left = min(abs(pos), 3 * self.max_qty)
            while left > 0:
                q = min(left, self.max_qty)
                if shock < 0:
                    self._add("sell", self._floor(bb - 2 * tick), q)
                else:
                    self._add("buy", self._ceil(ba + 2 * tick), q)
                left -= q
            return self.orders

        # Take liquidity only when the validated forecast pays for the spread
        took = 0
        if self.n_learn > 200 and shock == 0:
            hurdle = 0.5 * spread + max(tick, 0.3 * risk_vol)
            if alpha > hurdle and pos < self.soft_pos:
                self._add("buy", ba, self.max_qty)
                took = 1
            elif alpha < -hurdle and pos > -self.soft_pos:
                self._add("sell", bb, self.max_qty)
                took = -1

        # Passive quoting around an inventory-adjusted reservation price
        inv = pos / float(self.max_pos)
        skew = inv * (0.6 * spread + 1.5 * risk_vol + tick)
        res = mid + alpha - skew
        half = max(0.5 * tick, 0.4 * spread, 0.5 * risk_vol) + self.edge_adj
        if shock != 0:
            half += risk_vol

        bid = min(self._floor(res - half), self._floor(ba - tick))
        ask = max(self._ceil(res + half), self._ceil(bb + tick))

        # Never improve the touch by more than one tick
        bid = min(bid, self._floor(bb + tick))
        ask = max(ask, self._ceil(ba - tick))
        if ask - bid < tick * 0.5:
            if pos > 0:
                bid = self._floor(ask - tick)
            else:
                ask = self._ceil(bid + tick)

        quote_buy = pos < self.soft_pos and took >= 0 and shock >= 0
        quote_sell = pos > -self.soft_pos and took <= 0 and shock <= 0

        step = max(tick, self._ceil(0.5 * risk_vol))
        for lvl in range(3):
            if quote_buy:
                self._add("buy", self._floor(bid - lvl * step), self.max_qty)
            if quote_sell:
                self._add("sell", self._ceil(ask + lvl * step), self.max_qty)

        return self.orders
