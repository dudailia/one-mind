import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with an online-learned short-term forecast,
    adverse-selection feedback on its own fills, and a fast-move guard."""

    H = 10          # forecast horizon in steps
    NF = 7          # number of features
    MARK = 5        # markout horizon for own fills

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.var = None
        self.ema_slow = None
        self.spread_ema = None
        self.flow = 0.0
        self.flow_scale = 1.0
        self.prev_trades = []

        self.feats = []
        self.preds = []
        self.xtx = np.zeros((self.NF, self.NF))
        self.xty = np.zeros(self.NF)
        self.n_obs = 0
        self.beta = np.zeros(self.NF)
        self.score_pr = 0.0
        self.score_pp = 0.0
        self.n_scored = 0

        self.last_pos = 0
        self.last_cash = None
        self.fills = []
        self.edge_adj = 0.0

    # ---------- helpers ----------
    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-6) * self.tick, 6)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-6) * self.tick, 6)

    def _new_trades(self, obs):
        prices = obs.get("trade_prices") or []
        vols = obs.get("trade_volumes") or []
        cur = [(float(p), float(v)) for p, v in zip(prices, vols)]
        prev = self.prev_trades
        new = cur
        for k in range(len(prev) + 1):
            tail = prev[k:]
            if cur[:len(tail)] == tail:
                new = cur[len(tail):]
                break
        self.prev_trades = cur
        return new

    def _track_fills(self, pos, cash, mid, spread):
        if self.last_cash is not None and pos != self.last_pos:
            dq = pos - self.last_pos
            price = -(cash - self.last_cash) / dq
            if abs(price - mid) < 0.1 * mid:
                self.fills.append((len(self.mids), dq, price))
        self.last_pos = pos
        self.last_cash = cash

        now = len(self.mids)
        while self.fills and now - self.fills[0][0] >= self.MARK:
            _, dq, price = self.fills.pop(0)
            sign = 1.0 if dq > 0 else -1.0
            markout = sign * (mid - price)
            weight = min(1.0, abs(dq) / float(self.max_qty))
            step = max(-spread, min(spread, markout))
            self.edge_adj -= 0.08 * weight * step
        self.edge_adj *= 0.997
        self.edge_adj = max(0.0, min(3.0 * spread, self.edge_adj))

    def _learn(self, sigma):
        t = len(self.mids) - 1
        j = t - self.H
        if j < 0 or j >= len(self.feats):
            return
        x = self.feats[j]
        y = (self.mids[t] - self.mids[j]) / sigma
        y = max(-12.0, min(12.0, y))
        p = self.preds[j]
        if self.n_obs > 100:
            self.score_pr = 0.995 * self.score_pr + p * y
            self.score_pp = 0.995 * self.score_pp + p * p
            self.n_scored += 1
        decay = 0.9985
        self.xtx = decay * self.xtx + np.outer(x, x)
        self.xty = decay * self.xty + x * y
        self.n_obs += 1
        if self.n_obs >= 40:
            self.beta = np.linalg.solve(
                self.xtx + 25.0 * np.eye(self.NF), self.xty)

    def _features(self, bids, asks, mid, sigma):
        def clip(v, c=4.0):
            return max(-c, min(c, v))

        def ret(n):
            if len(self.mids) <= n:
                return 0.0
            d = self.mids[-1] - self.mids[-1 - n]
            return clip(d / (sigma * math.sqrt(n)))

        b1, a1 = float(bids[0][1]), float(asks[0][1])
        bt = sum(float(q) for _, q in bids)
        at = sum(float(q) for _, q in asks)
        return np.array([
            (b1 - a1) / max(b1 + a1, 1e-9),
            (bt - at) / max(bt + at, 1e-9),
            clip(self.flow / max(self.flow_scale, 1e-9)),
            ret(1),
            ret(5),
            ret(20),
            clip((mid - self.ema_slow) / (sigma * 7.0)),
        ])

    def _add(self, orders, room, side, price, qty):
        """Append a limit order; room is a mutable dict of remaining capacity."""
        q = int(min(qty, self.max_qty, room[side]))
        if q <= 0 or price <= 0 or len(orders) >= self.max_orders:
            return
        orders.append({"side": side, "type": "limit",
                       "price": round(price, 6), "qty": q})
        room[side] -= q

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list[dict]:
        try:
            return self._step(obs)
        except Exception:
            return []

    def _step(self, obs):
        tick = self.tick
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        if not bids or not asks:
            return []
        bb, ba = float(bids[0][0]), float(asks[0][0])
        mid = 0.5 * (bb + ba)
        if not math.isfinite(mid) or ba <= bb:
            return []
        spread = ba - bb
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))

        # Volatility and trend state
        if self.var is None:
            self.var = max(tick, 0.25 * spread) ** 2
            self.ema_slow = mid
            self.spread_ema = spread
        else:
            d = mid - self.mids[-1]
            cap = 5.0 * math.sqrt(self.var)
            d = max(-cap, min(cap, d))
            self.var = 0.98 * self.var + 0.02 * d * d
            self.ema_slow += 0.02 * (mid - self.ema_slow)
            self.spread_ema += 0.02 * (spread - self.spread_ema)
        # Keep the variance from collapsing in quiet periods
        self.var = max(self.var, (0.25 * tick) ** 2)
        sigma = math.sqrt(self.var)
        self.mids.append(mid)

        # Signed trade flow
        net = sum(v for _, v in self._new_trades(obs))
        self.flow = 0.8 * self.flow + net
        self.flow_scale = 0.99 * self.flow_scale + 0.01 * abs(self.flow) * 1.25

        self._track_fills(pos, cash, mid, max(self.spread_ema, tick))

        # Forecast, scaled by its own out-of-sample reliability
        self._learn(sigma)
        x = self._features(bids, asks, mid, sigma)
        pred = float(np.dot(self.beta, x))
        pred = max(-6.0, min(6.0, pred))
        self.feats.append(x)
        self.preds.append(pred)

        trust = 0.0
        if self.n_scored >= 60 and self.score_pp > 1e-9:
            trust = max(0.0, min(1.0, self.score_pr / (self.score_pp + 2.0)))
        alpha = trust * pred * sigma

        # Abrupt move detection
        shock = 0
        if len(self.mids) > 6:
            move = mid - self.mids[-6]
            if abs(move) > max(4.0 * sigma * math.sqrt(5.0),
                               1.5 * self.spread_ema, 3.0 * tick):
                shock = 1 if move > 0 else -1

        orders = []
        room = {"buy": self.max_pos - pos, "sell": self.max_pos + pos}

        # Cut inventory caught on the wrong side of an abrupt move
        if shock < 0 and pos > 30 and alpha <= 0.5 * spread:
            self._add(orders, room, "sell", bb, min(self.max_qty, pos - 30))
            return orders
        if shock > 0 and pos < -30 and alpha >= -0.5 * spread:
            self._add(orders, room, "buy", ba, min(self.max_qty, -pos - 30))
            return orders

        # Cross the spread only when the forecast pays for it
        cost = 0.5 * spread + tick + 0.3 * sigma
        took = 0
        excess = abs(alpha) - cost
        if excess > 0:
            target = min(0.7 * self.max_pos,
                         self.max_pos * (0.2 + 0.4 * excess / cost))
            if alpha > 0 and pos < target:
                self._add(orders, room, "buy", ba,
                          min(target - pos, float(asks[0][1])))
                took = 1
            elif alpha < 0 and pos > -target:
                self._add(orders, room, "sell", bb,
                          min(target + pos, float(bids[0][1])))
                took = -1

        # Passive quotes around an inventory-adjusted fair value
        b1, a1 = float(bids[0][1]), float(asks[0][1])
        micro = (bb * a1 + ba * b1) / max(b1 + a1, 1e-9)
        lean = max(-spread, min(spread, 0.6 * alpha))
        fair = mid + 0.3 * (micro - mid) + lean
        inv = pos / float(self.max_pos)
        reservation = fair - inv * (0.6 * self.spread_ema + 1.5 * sigma)
        edge = max(0.5 * tick, 0.2 * self.spread_ema, 0.25 * sigma)
        edge += self.edge_adj

        improve = tick if spread > 2.5 * tick else 0.0
        bid = self._floor(min(bb + improve, reservation - edge, ba - tick))
        ask = self._ceil(max(ba - improve, reservation + edge, bb + tick))
        gap = max(tick, self._ceil(0.5 * sigma))
        soft = 0.6 * self.max_pos

        # Always permit inventory-reducing quotes; limit adding ones
        allow_bid = took >= 0 and (pos < 0 or (shock >= 0 and pos < soft))
        allow_ask = took <= 0 and (pos > 0 or (shock <= 0 and pos > -soft))

        for level in range(3):
            if allow_bid:
                qty = self.max_qty
                if shock < 0:
                    qty = min(qty, -pos - level * self.max_qty)
                self._add(orders, room, "buy",
                          self._floor(bid - level * gap), qty)
            if allow_ask:
                qty = self.max_qty
                if shock > 0:
                    qty = min(qty, pos - level * self.max_qty)
                self._add(orders, room, "sell",
                          self._ceil(ask + level * gap), qty)

        return orders
