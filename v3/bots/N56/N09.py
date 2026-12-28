import math
import numpy as np


class Strategy:
    """
    Inventory-aware market maker with:
      - an online ridge regression that forecasts the short-horizon mid move,
      - out-of-sample calibration that shrinks the forecast when it is not working,
      - a shock detector that stops quoting into fast one-way moves,
      - selective liquidity taking when the forecast clearly exceeds the cost.
    """

    H = 5            # forecast horizon in steps
    NF = 4           # number of features

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.soft_pos = max(1, int(0.7 * self.max_pos))
        self.levels = 3

        self.n = 0
        self.mids = []
        self.slow_ema = None
        self.var_slow = None

        # Online regression state, shrunk towards a small microprice effect
        self.A = np.zeros((self.NF, self.NF))
        self.b = np.zeros(self.NF)
        self.R = 40.0 * np.eye(self.NF)
        self.w0 = np.array([0.5, 0.0, 0.0, 0.0])
        self.w = self.w0.copy()
        self.pending = []

        # Forecast calibration
        self.s_py = 0.0
        self.s_pp = 0.0

        # Shock state
        self.shock_dir = 0
        self.shock_timer = 0

    # ---------- helpers ----------

    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-6) * self.tick, 6)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-6) * self.tick, 6)

    def _flow(self, vols):
        num = 0.0
        den = 0.0
        w = 1.0
        for v in reversed(vols[-30:]):
            num += w * float(v)
            den += w * abs(float(v))
            w *= 0.9
        return num / den if den > 0 else 0.0

    def _update_stats(self, mid, spread):
        if self.var_slow is None:
            s0 = max(0.5 * self.tick, 0.25 * spread)
            self.var_slow = s0 * s0
            self.slow_ema = mid
        else:
            d = mid - self.mids[-1]
            cap = 4.0 * math.sqrt(self.var_slow)
            d = max(-cap, min(cap, d))
            alpha = max(0.01, 1.0 / (self.n + 5.0))
            self.var_slow += alpha * (d * d - self.var_slow)
            self.slow_ema += 0.03 * (mid - self.slow_ema)
        self.mids.append(mid)
        if len(self.mids) > 300:
            self.mids = self.mids[-150:]
        self.n += 1
        return max(math.sqrt(self.var_slow), 0.25 * self.tick)

    def _learn(self, mid):
        while self.pending and self.n - self.pending[0][0] >= self.H:
            _, x, m0, s0, raw = self.pending.pop(0)
            y = max(-8.0, min(8.0, (mid - m0) / s0))
            self.A = 0.998 * self.A + np.outer(x, x)
            self.b = 0.998 * self.b + x * y
            self.s_py = 0.995 * self.s_py + raw * y
            self.s_pp = 0.995 * self.s_pp + raw * raw
        try:
            w = np.linalg.solve(self.A + self.R, self.b + self.R @ self.w0)
            if np.all(np.isfinite(w)):
                self.w = np.clip(w, -2.0, 2.0)
        except Exception:
            pass

    def _update_shock(self, mid, sigma, spread):
        k = min(10, len(self.mids) - 1)
        if k < 3 or self.n < 15:
            return
        move = mid - self.mids[-1 - k]
        recent = mid - self.mids[-4]
        threshold = max(4.0 * sigma * math.sqrt(k), 1.5 * spread, 4.0 * self.tick)
        if abs(move) > threshold and move * recent > 0:
            self.shock_dir = 1 if move > 0 else -1
            self.shock_timer = 5
        elif self.shock_timer > 0:
            self.shock_timer -= 1
            if self.shock_timer == 0:
                self.shock_dir = 0

    # ---------- main ----------

    def on_tick(self, obs: dict) -> list[dict]:
        try:
            return self._decide(obs)
        except Exception:
            return []

    def _decide(self, obs):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        if not bids or not asks:
            return []

        tick = self.tick
        bb = float(bids[0][0])
        ba = float(asks[0][0])
        if not (math.isfinite(bb) and math.isfinite(ba)) or ba <= bb:
            return []

        mid = 0.5 * (bb + ba)
        spread = ba - bb
        pos = int(obs.get("position", 0))
        vols = list(obs.get("trade_volumes") or [])

        sigma = self._update_stats(mid, spread)
        self._learn(mid)
        self._update_shock(mid, sigma, spread)

        # ----- features and forecast -----
        qb = float(bids[0][1])
        qa = float(asks[0][1])
        imb = (qb - qa) / (qb + qa) if qb + qa > 0 else 0.0
        back = min(5, len(self.mids) - 1)
        ret = mid - self.mids[-1 - back]

        x = np.array([
            imb * 0.5 * spread / sigma,
            self._flow(vols),
            ret / (sigma * math.sqrt(5.0)),
            (mid - self.slow_ema) / (sigma * 4.0),
        ])
        x = np.clip(x, -4.0, 4.0)

        raw = float(np.dot(self.w, x))
        raw = max(-4.0, min(4.0, raw))
        self.pending.append((self.n, x, mid, sigma, raw))

        prior = 20.0
        conf = (self.s_py + 0.5 * prior) / (self.s_pp + prior)
        conf = max(0.0, min(1.0, conf))
        pred = conf * raw * sigma
        fair = mid + pred

        # ----- inventory skew -----
        inv = pos / float(self.max_pos)
        risk_unit = max(0.5 * spread, tick) + 1.5 * sigma
        skew = inv * risk_unit
        res = fair - skew

        orders = []
        buy_room = max(0, self.soft_pos - pos)
        sell_room = max(0, self.soft_pos + pos)
        shock = self.shock_dir

        min_ask = bb + tick
        max_bid = ba - tick

        def add(side, price, qty):
            qty = int(min(qty, self.max_qty))
            if qty > 0 and price > 0 and len(orders) < self.max_orders:
                orders.append({
                    "side": side,
                    "type": "limit",
                    "price": round(float(price), 6),
                    "qty": qty,
                })
                return qty
            return 0

        # ----- aggressive orders -----
        took = 0
        if shock < 0 and pos > 0:
            # Falling fast while long: cut risk
            sell_room -= add("sell", bb, min(pos, self.max_qty))
            took = -1
        elif shock > 0 and pos < 0:
            # Rising fast while short: cut risk
            buy_room -= add("buy", ba, min(-pos, self.max_qty))
            took = 1
        elif self.n > 150:
            hurdle = 0.5 * tick + 0.25 * sigma
            if res - ba > hurdle and shock >= 0 and buy_room > 0:
                q = min(self.max_qty, buy_room, max(1, int(qa)))
                buy_room -= add("buy", ba, q)
                took = 1
            elif bb - res > hurdle and shock <= 0 and sell_room > 0:
                q = min(self.max_qty, sell_room, max(1, int(qb)))
                sell_room -= add("sell", bb, q)
                took = -1

        # Avoid trading against our own aggressive order
        if took > 0:
            min_ask = ba + tick
        elif took < 0:
            max_bid = bb - tick

        # ----- passive quotes -----
        half = max(0.5 * tick, 0.35 * sigma)
        if shock != 0:
            half += sigma

        improve = tick if spread > 2.5 * tick else 0.0
        top_bid = min(self._floor(res - half), bb + improve, max_bid)
        top_ask = max(self._ceil(res + half), ba - improve, min_ask)
        top_bid = self._floor(top_bid)
        top_ask = self._ceil(top_ask)

        step = max(tick, round(0.5 * sigma / tick) * tick)

        quote_buy = True
        quote_sell = True
        if shock < 0 and pos >= 0:
            quote_buy = False
        if shock > 0 and pos <= 0:
            quote_sell = False

        # During a shock, only quote the risky side to flatten
        if shock < 0:
            buy_room = min(buy_room, max(0, -pos))
        elif shock > 0:
            sell_room = min(sell_room, max(0, pos))

        warm = self.n > 20
        n_levels = self.levels if warm else 1
        base_qty = self.max_qty if warm else max(1, self.max_qty // 2)

        for i in range(n_levels):
            if quote_buy and buy_room > 0:
                q = min(base_qty, buy_room)
                buy_room -= add("buy", self._floor(top_bid - i * step), q)
            if quote_sell and sell_room > 0:
                q = min(base_qty, sell_room)
                sell_room -= add("sell", self._ceil(top_ask + i * step), q)

        return orders[: self.max_orders]
