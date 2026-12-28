import math
import numpy as np


class Strategy:
    """Adaptive market maker with inventory skew, an online-learned short-term
    signal, markout-based spread widening and a price-shock regime."""

    H = 5            # prediction horizon (steps)
    MARK_H = 10      # markout horizon (steps)
    LOOK = 10        # shock detection lookback (steps)

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.soft_pos = 0.6 * self.max_pos
        self.rev_pos = int(0.4 * self.max_pos)

        self.n = 0
        self.mids = []
        self.sig = 2.0 * self.tick
        self.ema_slow = None
        self.avg_spread = None

        # Online regression: predicts the mid change over H steps
        self.w = np.array([0.3, 0.1, 0.0, 0.0])
        self.P = np.eye(4) * 0.02
        self.feats = []

        # Fill quality tracking
        self.prev_pos = 0
        self.prev_cash = None
        self.sent_market = False
        self.fills = []
        self.extra = 0.0

        # Shock state
        self.shock = 0
        self.phase = 0
        self.anchor = 0.0
        self.extreme = 0.0
        self.since_ext = 0
        self.shock_t = 0
        self.attempts = 0
        self.cooldown = 0

    def on_tick(self, obs: dict) -> list:
        try:
            orders = self._run(obs)
        except Exception:
            orders = []
        self.sent_market = any(o["type"] == "market" for o in orders)
        return orders[: self.max_orders]

    # ---------- helpers ----------
    @staticmethod
    def _valid(x):
        return x is not None and math.isfinite(x) and x > 0

    def _limit(self, side, price, qty):
        return {"side": side, "type": "limit",
                "price": round(price, 2), "qty": int(qty)}

    def _market(self, side, qty):
        return {"side": side, "type": "market", "qty": int(qty)}

    def _floor(self, p):
        return math.floor(p / self.tick + 1e-6) * self.tick

    def _ceil(self, p):
        return math.ceil(p / self.tick - 1e-6) * self.tick

    # ---------- learning ----------
    def _learn(self, mid):
        if len(self.feats) < self.H:
            return
        x, m0, s0, ok = self.feats.pop(0)
        if not ok or self.shock != 0:
            return
        y = max(-5.0, min(5.0, (mid - m0) / s0))
        lam = 0.9995 if float(np.trace(self.P)) < 0.08 else 1.0
        Px = self.P @ x
        k = Px / (lam + float(x @ Px))
        self.w = self.w + k * (y - float(self.w @ x))
        self.P = (self.P - np.outer(k, Px)) / lam
        self.P = 0.5 * (self.P + self.P.T)

    def _track_fills(self, mid, pos, cash):
        if self.prev_cash is not None:
            dpos = pos - self.prev_pos
            dcash = cash - self.prev_cash
            if dpos != 0 and not self.sent_market and self.shock == 0:
                self.fills.append((self.n, dpos, dcash))
        self.prev_pos = pos
        self.prev_cash = cash

        while self.fills and self.n - self.fills[0][0] >= self.MARK_H:
            _, dp, dc = self.fills.pop(0)
            edge = (dp * mid + dc) / abs(dp)
            edge = max(-5 * self.sig, min(5 * self.sig, edge))
            # Widen when fills lose money, tighten when they earn
            if edge < 0:
                self.extra += 0.08 * min(-edge, 3 * self.tick)
            else:
                self.extra -= 0.08 * min(edge, 3 * self.tick)
            self.extra = max(0.0, min(5 * self.tick, self.extra))
        # Slow decay so quoting always resumes
        self.extra *= 0.998

    # ---------- shock regime ----------
    def _update_shock(self, mid, spread):
        if self.cooldown > 0:
            self.cooldown -= 1

        if self.shock == 0:
            if (self.n > 30 and self.cooldown == 0
                    and len(self.mids) > self.LOOK):
                move = mid - self.mids[-1 - self.LOOK]
                thr = max(4.5 * self.sig * math.sqrt(self.LOOK),
                          8 * self.tick, 1.5 * self.avg_spread)
                if abs(move) > thr:
                    self.shock = 1 if move > 0 else -1
                    self.phase = 0
                    self.anchor = self.ema_slow
                    if (mid - self.anchor) * self.shock < 0.5 * abs(move):
                        self.anchor = self.mids[-1 - self.LOOK]
                    self.extreme = mid
                    self.since_ext = 0
                    self.shock_t = 0
                    self.attempts = 0
            return

        d = self.shock
        self.shock_t += 1
        if (mid - self.extreme) * d > 0:
            self.extreme = mid
            self.since_ext = 0
            if self.phase == 1:
                self.phase = 0
                self.attempts += 1
        else:
            self.since_ext += 1

        size = max(abs(self.extreme - self.anchor), self.tick)
        remaining = (mid - self.anchor) * d / size
        if (self.phase == 0 and self.attempts < 2 and self.since_ext >= 5
                and 1.0 - remaining >= 0.12):
            self.phase = 1

        if remaining < 0.35 or self.shock_t > 150 or self.since_ext > 80:
            self.shock = 0
            self.phase = 0
            self.cooldown = 15
            self.ema_slow = mid

    def _shock_orders(self, mid, bb, ba, spread, pos):
        orders = []
        d = self.shock
        size = abs(self.extreme - self.anchor)

        if self.phase == 0:
            # Only reduce risk while the move is still running
            if pos == 0:
                return orders
            side = "sell" if pos > 0 else "buy"
            left = abs(pos)
            if pos * d < 0 and left > 20 and spread < 0.3 * size:
                for _ in range(2):
                    q = min(self.max_qty, left)
                    if q > 0:
                        orders.append(self._market(side, q))
                        left -= q
            if left > 0:
                q = min(self.max_qty, left)
                price = ba if side == "sell" else bb
                orders.append(self._limit(side, price, q))
            return orders

        # Phase 1: the move has stalled, position for a partial retracement
        target = -d * self.rev_pos
        need = target - pos
        if need * d >= 0:
            return orders
        side = "buy" if need > 0 else "sell"
        left = abs(need)
        remaining = (mid - self.anchor) * d
        if spread < 0.2 * remaining:
            q = min(self.max_qty, left)
            orders.append(self._market(side, q))
            left -= q
        if left > 0:
            q = min(self.max_qty, left)
            if side == "buy":
                price = min(bb + self.tick, ba - self.tick)
            else:
                price = max(ba - self.tick, bb + self.tick)
            orders.append(self._limit(side, price, q))
        return orders

    # ---------- main ----------
    def _run(self, obs):
        self.n += 1
        t = self.tick
        pos = int(obs.get("position", 0) or 0)
        cash = float(obs.get("cash", 0.0) or 0.0)
        bb, ba = obs.get("best_bid"), obs.get("best_ask")
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        if not (self._valid(bb) and self._valid(ba)) or ba <= bb:
            return []
        if not bids or not asks:
            return []

        bb, ba = float(bb), float(ba)
        mid = 0.5 * (bb + ba)
        spread = ba - bb

        if self.ema_slow is None:
            self.ema_slow = mid
            self.avg_spread = spread

        # Volatility, with outliers clipped so shocks do not inflate it
        if self.mids:
            r = abs(mid - self.mids[-1])
            r = min(r, 4 * self.sig)
            a = 0.05 if self.n < 60 else 0.015
            var = (1 - a) * self.sig ** 2 + a * r * r
            self.sig = max(math.sqrt(var), 0.3 * t)

        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids.pop(0)

        self._learn(mid)
        self._track_fills(mid, pos, cash)
        self._update_shock(mid, spread)
        if self.shock == 0:
            self.ema_slow += 0.03 * (mid - self.ema_slow)
            self.avg_spread += 0.02 * (spread - self.avg_spread)

        # Features, in units of volatility
        s = self.sig
        wts = (1.0, 0.6, 0.35, 0.2, 0.1)
        bq = sum(wt * float(l[1]) for wt, l in zip(wts, bids))
        aq = sum(wt * float(l[1]) for wt, l in zip(wts, asks))
        imb = (bq - aq) / (bq + aq) if bq + aq > 0 else 0.0

        vols = obs.get("trade_volumes") or []
        num = den = 0.0
        decay = 1.0
        for v in reversed(vols[-30:]):
            num += decay * float(v)
            den += decay * abs(float(v))
            decay *= 0.9
        flow = num / den if den > 0 else 0.0

        ret = mid - self.mids[-4] if len(self.mids) >= 4 else 0.0
        x = np.array([
            imb,
            flow,
            max(-4.0, min(4.0, ret / s)),
            max(-4.0, min(4.0, (mid - self.ema_slow) / (3.0 * s))),
        ])
        self.feats.append((x, mid, s, self.shock == 0))
        alpha = max(-1.5, min(1.5, float(self.w @ x))) * s

        if self.shock != 0:
            return self._shock_orders(mid, bb, ba, spread, pos)

        # Reservation price
        inv = pos / float(self.max_pos)
        skew = inv * (1.5 * t + 1.5 * s + 0.25 * spread)
        fair = mid + alpha - skew

        min_half = max(0.5 * t, 0.35 * s) + self.extra
        if self.cooldown > 0:
            min_half += s

        bid = min(self._floor(fair - min_half), bb + t, ba - t)
        ask = max(self._ceil(fair + min_half), ba - t, bb + t)
        # In a tight market, join the touch instead of crossing
        if spread < 2.5 * t:
            bid = min(bid, bb)
            ask = max(ask, ba)
        bid, ask = self._floor(bid), self._ceil(ask)
        if ask - bid < t * 0.5:
            bid -= t
            ask += t

        orders = []
        buy_room = self.max_pos - pos
        sell_room = self.max_pos + pos

        # Emergency inventory reduction when the signal is also adverse
        if abs(pos) > 0.7 * self.max_pos and alpha * pos < 0:
            if abs(alpha) > 0.5 * s and spread < 3 * s + 2 * t:
                orders.append(self._market("sell" if pos > 0 else "buy",
                                           min(self.max_qty, abs(pos))))
                if pos > 0:
                    sell_room -= self.max_qty
                else:
                    buy_room -= self.max_qty

        step = max(t, self._ceil(0.5 * s))
        for lvl in range(3):
            if pos < self.soft_pos:
                scale = 1.0 - max(0.0, pos / self.soft_pos)
                q = max(1, int(round(self.max_qty * min(1.0, 0.3 + scale))))
                q = min(q, buy_room, self.max_qty)
                p = bid - lvl * step
                if q > 0 and p > 0:
                    orders.append(self._limit("buy", p, q))
                    buy_room -= q
            if pos > -self.soft_pos:
                scale = 1.0 - max(0.0, -pos / self.soft_pos)
                q = max(1, int(round(self.max_qty * min(1.0, 0.3 + scale))))
                q = min(q, sell_room, self.max_qty)
                p = ask + lvl * step
                if q > 0:
                    orders.append(self._limit("sell", p, q))
                    sell_room -= q
        return orders
