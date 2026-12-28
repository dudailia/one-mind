import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with an online-learned short-term signal,
    a shock guard, and a small post-shock rebound trade."""

    HORIZON = 5
    NF = 5

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.n = 0
        self.vol_fast = self.tick
        self.vol_slow = self.tick
        self.spread_ema = None
        self.slow_ema = None

        # Recursive least squares for the short-horizon forecast
        self.w = np.zeros(self.NF)
        self.P = np.eye(self.NF) / 50.0
        self.pending = []
        self.n_obs = 0
        self.cov_py = 0.0
        self.var_p = 1e-6

        # Shock / rebound state
        self.shock_dir = 0
        self.shock_ref = 0.0
        self.shock_ext = 0.0
        self.shock_cool = 0
        self.shock_age = 0
        self.rebound = 0
        self.rebound_age = 0

    # ---------- helpers ----------
    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-6) * self.tick, 6)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-6) * self.tick, 6)

    @staticmethod
    def _valid(x):
        return x is not None and math.isfinite(x) and x > 0

    def _ret(self, k):
        if len(self.mids) <= 1:
            return 0.0
        k = min(k, len(self.mids) - 1)
        return self.mids[-1] - self.mids[-1 - k]

    def _learn(self, mid):
        while self.pending and self.n - self.pending[0][0] >= self.HORIZON:
            _, x, m0, s0, pred = self.pending.pop(0)
            y = max(-6.0, min(6.0, (mid - m0) / s0))
            self.cov_py = 0.995 * self.cov_py + 0.005 * pred * y
            self.var_p = 0.995 * self.var_p + 0.005 * pred * pred
            lam = 0.9995
            Px = self.P @ x
            gain = Px / (lam + float(x @ Px))
            self.w = self.w + gain * (y - float(self.w @ x))
            self.P = (self.P - np.outer(gain, Px)) / lam
            self.P = 0.5 * (self.P + self.P.T)
            if float(np.trace(self.P)) > 10.0:
                self.P = np.eye(self.NF) / 50.0
            self.n_obs += 1

    def _update_shock(self, mid, flow, sigma):
        base = max(self.vol_slow * 1.25, 0.5 * self.tick)
        move = self._ret(20)
        z = move / (base * math.sqrt(20.0))
        triggered = (
            self.n > 40
            and abs(z) > 3.5
            and abs(move) > 5 * self.tick
            and flow * move >= 0
        )

        if triggered:
            d = 1 if move > 0 else -1
            if self.shock_dir != d and self.rebound != -d * -1:
                if self.rebound == 0 or self.rebound != d:
                    self.shock_dir = d
                    window = self.mids[-40:]
                    self.shock_ref = float(np.median(window[:20]))
                    self.shock_ext = mid
                    self.shock_age = 0
                    self.rebound = 0
            if self.shock_dir == d:
                self.shock_cool = 10

        if self.shock_dir == 0:
            return

        self.shock_age += 1
        self.shock_cool = max(0, self.shock_cool - 1)
        d = self.shock_dir

        if (mid - self.shock_ext) * d > 0:
            self.shock_ext = mid
            if self.rebound != 0:
                # New extreme: the rebound idea was wrong, so stop out
                self.rebound = 0
                self.shock_cool = 10

        size = abs(self.shock_ext - self.shock_ref)
        retraced = (self.shock_ext - mid) * d

        if self.rebound == 0:
            if (
                size > 8 * self.tick
                and 0.15 * size < retraced < 0.45 * size
                and self._ret(5) * d < 0
                and flow * d < 0.1
            ):
                self.rebound = -d
                self.rebound_age = 0
                self.shock_cool = 0
        else:
            self.rebound_age += 1
            if retraced > 0.65 * size or self.rebound_age > 150:
                self.rebound = 0
                self.shock_dir = 0
                self.shock_cool = 0
                return

        if self.shock_age > 400 or (self.rebound == 0 and retraced > 0.65 * size):
            self.shock_dir = 0
            self.shock_cool = 0
            self.rebound = 0

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list[dict]:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._valid(bb) or not self._valid(ba) or ba <= bb:
            return []
        bb = float(bb)
        ba = float(ba)
        mid = 0.5 * (bb + ba)
        spread = ba - bb
        pos = int(obs.get("position", 0))

        # --- state updates ---
        self.n += 1
        if self.mids:
            change = abs(mid - self.mids[-1])
            self.vol_fast += 0.1 * (change - self.vol_fast)
            capped = min(change, 5.0 * max(self.vol_slow, 0.5 * tick))
            rate = max(0.01, 1.0 / (self.n + 1.0))
            self.vol_slow += rate * (capped - self.vol_slow)
        self.mids.append(mid)
        if len(self.mids) > 300:
            self.mids = self.mids[-200:]

        if self.slow_ema is None:
            self.slow_ema = mid
            self.spread_ema = spread
        self.slow_ema += 0.03 * (mid - self.slow_ema)
        self.spread_ema += 0.02 * (
            min(spread, 4.0 * self.spread_ema) - self.spread_ema
        )
        sigma = max(1.25 * max(self.vol_fast, self.vol_slow), 0.3 * tick)

        # --- features ---
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = sum(float(l[1]) / (i + 1) for i, l in enumerate(bids[:3]))
        aq = sum(float(l[1]) / (i + 1) for i, l in enumerate(asks[:3]))
        imb = (bq - aq) / (bq + aq) if bq + aq > 0 else 0.0

        vols = obs.get("trade_volumes")
        flow = 0.0
        if vols is not None and len(vols) > 0:
            v = np.asarray(vols, dtype=float)[-30:]
            decay = np.exp(-np.arange(len(v))[::-1] / 10.0)
            denom = float(np.sum(np.abs(v) * decay))
            if denom > 0:
                flow = float(np.sum(v * decay)) / denom

        x = np.array([
            imb,
            flow,
            self._ret(1) / sigma,
            self._ret(5) / (sigma * 2.24),
            (mid - self.slow_ema) / (sigma * 4.0),
        ])
        x = np.clip(np.nan_to_num(x), -3.0, 3.0)

        # --- forecast, scaled by its out-of-sample accuracy ---
        self._learn(mid)
        pred = max(-3.0, min(3.0, float(self.w @ x)))
        self.pending.append((self.n, x, mid, sigma, pred))
        calib = max(0.0, min(1.0, self.cov_py / (self.var_p + 1e-6)))
        shrink = self.n_obs / (self.n_obs + 200.0)
        alpha = pred * sigma * calib * shrink
        cap = max(2.0 * spread, 2.0 * sigma)
        alpha = max(-cap, min(cap, alpha))

        self._update_shock(mid, flow, sigma)
        stress = self.shock_dir if self.shock_cool > 0 else 0

        orders = []
        take_side = None
        normal_spread = max(self.spread_ema, tick)
        spread_ok = spread <= 3.0 * normal_spread + tick

        # --- aggressive orders, always price-capped limits ---
        target = 0
        if self.rebound != 0:
            target = self.rebound * int(0.4 * self.max_pos)
            gap = target - pos
            if gap * self.rebound > 0 and spread_ok:
                take_side = "buy" if gap > 0 else "sell"
                self._add(orders, take_side, ba if gap > 0 else bb,
                          min(abs(gap), self.max_qty))
        elif stress != 0 and pos * stress < 0:
            excess = abs(pos) - int(0.1 * self.max_pos)
            if excess > 0:
                take_side = "buy" if pos < 0 else "sell"
                price = ba if pos < 0 else bb
                left = min(excess, 3 * self.max_qty)
                while left > 0:
                    q = min(left, self.max_qty)
                    self._add(orders, take_side, price, q)
                    left -= q
        elif stress == 0 and self.n_obs > 300 and spread_ok:
            hurdle = 0.5 * spread + 0.5 * tick + 0.25 * sigma
            lim = int(0.5 * self.max_pos)
            if alpha > hurdle and pos < lim:
                take_side = "buy"
                self._add(orders, "buy", ba, min(self.max_qty, lim - pos))
            elif alpha < -hurdle and pos > -lim:
                take_side = "sell"
                self._add(orders, "sell", bb, min(self.max_qty, lim + pos))

        # --- passive quotes around a reservation price ---
        inv = (pos - target) / float(self.max_pos)
        inv = max(-1.0, min(1.0, inv))
        skew = inv * (1.2 * min(spread, 3.0 * normal_spread) + 2.0 * sigma)
        res = mid + alpha - skew
        half = max(0.5 * tick, 0.25 * spread, 0.3 * sigma)
        if stress != 0:
            half = max(half, 1.5 * sigma, 0.5 * spread)

        improve = tick if spread > 2.5 * tick else 0.0
        bid_cap = bb + improve
        ask_cap = ba - improve
        if inv < -0.5:
            bid_cap = max(bid_cap, ba - tick)
        if inv > 0.5:
            ask_cap = min(ask_cap, bb + tick)

        bid = self._floor(min(res - half, bid_cap))
        ask = self._ceil(max(res + half, ask_cap))
        if ask <= bid:
            ask = round(bid + tick, 6)

        soft = int(0.7 * self.max_pos)
        buy_room = max(0, soft - pos)
        sell_room = max(0, soft + pos)

        # Do not add inventory against a fast one-sided move
        if stress < 0:
            buy_room = max(0, -pos)
        elif stress > 0:
            sell_room = max(0, pos)
        if self.rebound > 0:
            sell_room = max(0, pos - target)
        elif self.rebound < 0:
            buy_room = max(0, target - pos)

        if take_side == "buy":
            sell_room = 0
            buy_room = max(0, buy_room - sum(o["qty"] for o in orders))
        elif take_side == "sell":
            buy_room = 0
            sell_room = max(0, sell_room - sum(o["qty"] for o in orders))

        step = max(tick, self._ceil(0.5 * sigma))
        for level in range(3):
            if buy_room > 0:
                q = min(self.max_qty, buy_room)
                self._add(orders, "buy", bid - level * step, q)
                buy_room -= q
            if sell_room > 0:
                q = min(self.max_qty, sell_room)
                self._add(orders, "sell", ask + level * step, q)
                sell_room -= q

        return orders[:self.max_orders]

    def _add(self, orders, side, price, qty):
        qty = int(min(qty, self.max_qty))
        price = round(round(price / self.tick) * self.tick, 6)
        if qty > 0 and price > 0 and len(orders) < self.max_orders:
            orders.append({
                "side": side,
                "type": "limit",
                "price": float(price),
                "qty": qty,
            })
