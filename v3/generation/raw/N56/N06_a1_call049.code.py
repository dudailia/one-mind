import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with an online-learned short-term fair value.

    - Fair value = mid + shrunken forecast from book imbalance, flow and returns.
    - Quote width adapts to volatility and to measured adverse selection.
    - Quotes are skewed to pull inventory back toward zero.
    - Liquidity is taken only when the forecast clearly pays for the spread,
      or to cut a large position that is moving the wrong way.
    """

    H = 5          # forecast / markout horizon in steps
    NF = 5         # number of features
    WARMUP = 150   # learned samples required before taking liquidity

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.n = 0
        self.mids = []
        self.last_mid = None
        self.ema_slow = None
        self.var_fast = (0.7 * self.tick) ** 2
        self.var_slow = (0.7 * self.tick) ** 2

        self.prev_prices = []
        self.prev_vols = []
        self.flow = 0.0
        self.flow_abs = 1.0

        self.A = np.zeros((self.NF, self.NF))
        self.b = np.zeros(self.NF)
        self.ridge = 40.0
        self.w0 = np.array([0.15, 0.10, 0.10, 0.0, 0.0])
        self.w = self.w0.copy()
        self.pending = []      # (step index, features, mid, sigma, raw prediction)
        self.learned = 0
        self.s_py = 0.0
        self.s_pp = 0.0

        self.last_pos = 0
        self.last_fair = None
        self.fills = []        # (step index, sign, qty, fair value when quoted)
        self.adverse = 0.3 * self.tick

    # ---------- helpers ----------

    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-6) * self.tick, 6)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-6) * self.tick, 6)

    def _new_trades(self, prices, vols):
        """Return signed sizes of trades that were not in the previous window."""
        old_p, old_v = self.prev_prices, self.prev_vols
        m = len(old_p)
        start = 0
        for k in range(m + 1):
            keep = m - k
            if keep > len(prices):
                continue
            if old_p[k:] == prices[:keep] and old_v[k:] == vols[:keep]:
                start = keep
                break
        self.prev_prices, self.prev_vols = prices, vols
        return vols[start:]

    def _update_vol(self, mid):
        if self.last_mid is not None:
            d2 = (mid - self.last_mid) ** 2
            self.var_fast += 0.10 * (d2 - self.var_fast)
            capped = min(d2, 16.0 * self.var_slow + self.tick ** 2)
            rate = max(0.01, 1.0 / (self.n + 10.0))
            self.var_slow += rate * (capped - self.var_slow)
        self.last_mid = mid
        if self.ema_slow is None:
            self.ema_slow = mid
        else:
            self.ema_slow += 0.02 * (mid - self.ema_slow)

    def _learn(self, mid):
        while self.pending and self.n - self.pending[0][0] >= self.H:
            _, x, m0, s0, pred = self.pending.pop(0)
            y = max(-6.0, min(6.0, (mid - m0) / s0))
            self.A = 0.999 * self.A + np.outer(x, x)
            self.b = 0.999 * self.b + x * y
            self.s_py = 0.998 * self.s_py + pred * y
            self.s_pp = 0.998 * self.s_pp + pred * pred
            self.learned += 1
        lhs = self.A + self.ridge * np.eye(self.NF)
        self.w = np.linalg.solve(lhs, self.b + self.ridge * self.w0)

    def _update_markouts(self, mid, pos, sigma):
        d = pos - self.last_pos
        if d != 0 and self.last_fair is not None:
            self.fills.append((self.n, 1 if d > 0 else -1, abs(d), self.last_fair))
        self.last_pos = pos
        while self.fills and self.n - self.fills[0][0] >= self.H:
            _, sgn, qty, ref = self.fills.pop(0)
            cost = sgn * (ref - mid)
            cost = max(-5.0 * sigma, min(5.0 * sigma, cost))
            rate = 0.03 * min(1.0, qty / 10.0)
            self.adverse += rate * (cost - self.adverse)
        # Slow decay toward the prior so quoting can always resume.
        self.adverse += 0.001 * (0.3 * self.tick - self.adverse)

    def _features(self, obs, mid, bb, ba, sigma):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = float(bids[0][1]) if bids else 0.0
        aq = float(asks[0][1]) if asks else 0.0
        top = (bq - aq) / (bq + aq) if bq + aq > 0 else 0.0

        db = sum(float(q) * 0.7 ** i for i, (_, q) in enumerate(bids[:5]))
        da = sum(float(q) * 0.7 ** i for i, (_, q) in enumerate(asks[:5]))
        depth = (db - da) / (db + da) if db + da > 0 else 0.0

        flow = self.flow / (self.flow_abs + 1e-9)
        flow = max(-1.0, min(1.0, flow))

        back = self.mids[-6] if len(self.mids) >= 6 else self.mids[0]
        ret = (mid - back) / (sigma * math.sqrt(5.0))
        dev = (mid - self.ema_slow) / (sigma * 7.0)
        ret = max(-3.0, min(3.0, ret))
        dev = max(-3.0, min(3.0, dev))
        return np.array([top, depth, flow, ret, dev])

    def _ladder(self, side, top_price, step, levels, room):
        orders = []
        for i in range(levels):
            qty = min(self.max_qty, room)
            if qty <= 0:
                break
            if side == "buy":
                price = self._floor(top_price - i * step)
            else:
                price = self._ceil(top_price + i * step)
            if price <= 0:
                break
            orders.append({"side": side, "type": "limit",
                           "price": price, "qty": int(qty)})
            room -= qty
        return orders

    # ---------- main ----------

    def on_tick(self, obs: dict) -> list:
        try:
            return self._step(obs)
        except Exception:
            return []

    def _step(self, obs):
        bb, ba, mid = obs.get("best_bid"), obs.get("best_ask"), obs.get("mid")
        if bb is None or ba is None or mid is None:
            return []
        bb, ba, mid = float(bb), float(ba), float(mid)
        if not (math.isfinite(bb) and math.isfinite(ba) and math.isfinite(mid)):
            return []
        if bb <= 0 or ba <= bb:
            return []

        tick = self.tick
        pos = int(obs.get("position", 0))
        self.n += 1

        # State updates
        self._update_vol(mid)
        self.mids.append(mid)
        if len(self.mids) > 60:
            self.mids.pop(0)

        new = self._new_trades(list(obs.get("trade_prices") or []),
                               list(obs.get("trade_volumes") or []))
        self.flow = 0.85 * self.flow + float(sum(new))
        self.flow_abs = 0.85 * self.flow_abs + float(sum(abs(v) for v in new))

        sigma = max(math.sqrt(self.var_slow),
                    0.7 * math.sqrt(self.var_fast), 0.3 * tick)
        self._learn(mid)
        self._update_markouts(mid, pos, sigma)

        # Forecast, shrunk by its realised out-of-sample skill
        x = self._features(obs, mid, bb, ba, sigma)
        pred = float(np.dot(self.w, x))
        pred = max(-3.0, min(3.0, pred))
        self.pending.append((self.n, x, mid, sigma, pred))
        skill = (self.s_py + 2.5) / (self.s_pp + 5.0)
        skill = max(0.0, min(1.0, skill))
        alpha = skill * pred * sigma
        fair = mid + alpha
        self.last_fair = fair

        half_spread = 0.5 * (ba - bb)
        inv = pos / float(max(1, self.max_pos))
        stressed = self.n > 30 and self.var_fast > 8.0 * self.var_slow
        back = self.mids[-6] if len(self.mids) >= 6 else self.mids[0]
        trend = mid - back

        room_buy = max(0, self.max_pos - pos)
        room_sell = max(0, self.max_pos + pos)

        # Take liquidity only when the forecast pays for it
        if self.learned >= self.WARMUP and skill > 0.3:
            need = half_spread + 0.5 * tick + 0.25 * sigma
            limit = int(0.6 * self.max_pos)
            if alpha > need and pos < limit:
                qty = min(2 * self.max_qty, limit - pos)
                return self._ladder("buy", ba, 0.0, 2, qty)
            if alpha < -need and pos > -limit:
                qty = min(2 * self.max_qty, limit + pos)
                return self._ladder("sell", bb, 0.0, 2, qty)

        # Cut a large position that is moving against us, if exit cost is sane
        if abs(inv) > 0.5 and half_spread < 3.0 * sigma + tick:
            against = -trend if pos > 0 else trend
            alpha_against = -alpha if pos > 0 else alpha
            if against > 4.0 * sigma and alpha_against > -0.1 * sigma:
                qty = min(2 * self.max_qty, abs(pos))
                if pos > 0:
                    return self._ladder("sell", bb, 0.0, 2, qty)
                return self._ladder("buy", ba, 0.0, 2, qty)

        # Passive quoting around an inventory-adjusted reservation price
        half = max(0.5 * tick, self.adverse + 0.4 * tick, 0.35 * sigma)
        half = min(half, 4.0 * sigma + tick)
        if stressed:
            half *= 1.8
        reservation = fair - inv * (0.8 * half + 1.2 * sigma)

        bid_top = min(reservation - half, bb + tick, ba - tick)
        ask_top = max(reservation + half, ba - tick, bb + tick)
        bid_top = self._floor(bid_top)
        ask_top = self._ceil(ask_top)
        if bid_top >= ask_top:
            if pos > 0:
                bid_top = self._floor(ask_top - tick)
            else:
                ask_top = self._ceil(bid_top + tick)

        step = max(tick, round(0.5 * sigma / tick) * tick)
        max_levels = max(1, min(3, self.max_orders // 2))
        buy_levels = sell_levels = max_levels

        # Slow down accumulation as inventory grows
        if inv > 0.4:
            buy_levels = 1
        if inv < -0.4:
            sell_levels = 1
        if inv > 0.8:
            buy_levels = 0
        if inv < -0.8:
            sell_levels = 0

        # In a violent move, do not add to a position against the move
        if stressed:
            if trend < 0:
                buy_levels = min(buy_levels, 1 if pos <= 0 else 0)
            elif trend > 0:
                sell_levels = min(sell_levels, 1 if pos >= 0 else 0)

        orders = self._ladder("buy", bid_top, step, buy_levels, room_buy)
        orders += self._ladder("sell", ask_top, step, sell_levels, room_sell)
        return orders[:self.max_orders]
