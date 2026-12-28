import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with online short-horizon prediction,
    markout-based quote widening, and flash-move protection/rebound logic."""

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.soft_pos = int(0.6 * self.max_pos)

        self.n = 0
        self.mids = []
        self.var = None
        self.spread_avg = None
        self.ema_fast = None
        self.ema_slow = None

        # Online ridge regression: features -> mid change over `hor` steps
        self.hor = 5
        self.feats = []
        self.A = np.eye(3) * 20.0
        self.b = np.zeros(3)

        # Passive-fill quality tracking
        self.last_pos = 0
        self.last_cash = None
        self.sent_aggressive = False
        self.pending = []
        self.markout = 0.0
        self.fill_count = 0
        self.widen = 0.0

        # Flash-move state
        self.event_dir = 0
        self.event_start = 0.0
        self.event_extreme = 0.0
        self.event_step = 0
        self.rebound = False

    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            return []

    # ---------- helpers ----------

    def _valid(self, x):
        return x is not None and math.isfinite(x) and x > 0

    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-6) * self.tick, 6)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-6) * self.tick, 6)

    def _limit(self, side, price, qty):
        return {
            "side": side,
            "type": "limit",
            "price": float(round(price, 6)),
            "qty": int(qty),
        }

    def _track_fills(self, mid, pos, cash):
        if self.last_cash is not None:
            dpos = pos - self.last_pos
            if dpos != 0 and not self.sent_aggressive:
                price = -(cash - self.last_cash) / dpos
                if abs(price - mid) < 0.1 * mid:
                    sign = 1 if dpos > 0 else -1
                    self.pending.append((self.n + 10, sign, price))
        self.last_pos = pos
        self.last_cash = cash

        while self.pending and self.pending[0][0] <= self.n:
            _, sign, price = self.pending.pop(0)
            pnl = sign * (mid - price)
            lim = 10.0 * self.tick + 3.0 * self.spread_avg
            pnl = max(-lim, min(lim, pnl))
            self.markout += 0.05 * (pnl - self.markout)
            self.fill_count += 1
            if self.fill_count >= 10:
                if self.markout < 0:
                    self.widen = min(6.0, self.widen + 0.1)
                elif self.markout > 0.25 * self.tick:
                    self.widen = max(0.0, self.widen - 0.1)
        # Slow decay so quoting can resume after a bad stretch
        self.widen = max(0.0, self.widen - 0.002)

    def _update_event(self, mid, sigma):
        k = min(10, len(self.mids) - 1)
        if k < 3 or self.n < 30:
            return 0
        ref = self.mids[-1 - k]
        move = mid - ref
        threshold = max(
            3.5 * sigma * math.sqrt(k),
            2.5 * self.spread_avg,
            6.0 * self.tick,
        )
        shock = 0
        if move < -threshold:
            shock = -1
        elif move > threshold:
            shock = 1

        if shock != 0 and self.event_dir == 0:
            self.event_dir = shock
            self.event_start = ref
            self.event_extreme = mid
            self.event_step = self.n
            self.rebound = False

        if self.event_dir != 0:
            d = self.event_dir
            if (mid - self.event_extreme) * d > 0:
                self.event_extreme = mid
                self.event_step = self.n
                self.rebound = False
            size = abs(self.event_extreme - self.event_start)
            back = (self.event_extreme - mid) * d
            frac = back / size if size > 0 else 1.0
            turning = (mid - self.ema_fast) * d < 0
            waited = self.n - self.event_step
            if not self.rebound and 0.15 < frac < 0.45 and turning and waited >= 3:
                self.rebound = True
            if frac > 0.6 or waited > 200:
                self.event_dir = 0
                self.rebound = False
        return shock

    # ---------- main logic ----------

    def _decide(self, obs):
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        if not self._valid(bb) or not self._valid(ba) or ba <= bb:
            self.last_pos = pos
            self.last_cash = cash
            return []

        tick = self.tick
        mid = 0.5 * (bb + ba)
        spread = ba - bb
        self.n += 1

        # Volatility, average spread and moving averages
        if self.var is None:
            self.var = (0.5 * spread) ** 2 + tick ** 2
            self.spread_avg = spread
            self.ema_fast = mid
            self.ema_slow = mid
        else:
            sig = math.sqrt(self.var)
            d = mid - self.mids[-1]
            d = max(-4.0 * sig, min(4.0 * sig, d))
            self.var += 0.03 * (d * d - self.var)
            self.var = max(self.var, (0.2 * tick) ** 2)
            self.spread_avg += 0.03 * (
                min(spread, 5.0 * self.spread_avg) - self.spread_avg
            )
            self.ema_fast += 0.3 * (mid - self.ema_fast)
            self.ema_slow += 0.05 * (mid - self.ema_slow)
        sigma = math.sqrt(self.var)

        self.mids.append(mid)
        if len(self.mids) > 300:
            self.mids = self.mids[-150:]

        self._track_fills(mid, pos, cash)

        # Features: book imbalance, recent trade flow, momentum
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = sum(float(l[1]) / (i + 1) for i, l in enumerate(bids[:3]))
        aq = sum(float(l[1]) / (i + 1) for i, l in enumerate(asks[:3]))
        imb = (bq - aq) / (bq + aq) if bq + aq > 0 else 0.0
        vols = list(obs.get("trade_volumes") or [])[-15:]
        tot = sum(abs(v) for v in vols)
        flow = sum(vols) / tot if tot > 0 else 0.0
        mom = (self.ema_fast - self.ema_slow) / (3.0 * sigma + tick)
        mom = max(-2.0, min(2.0, mom))
        x = np.array([imb, flow, mom], dtype=float)

        self.feats.append((mid, x))
        if len(self.feats) > self.hor:
            old_mid, old_x = self.feats.pop(0)
            lim = 5.0 * sigma * math.sqrt(self.hor)
            y = max(-lim, min(lim, mid - old_mid))
            self.A = 0.998 * self.A + np.outer(old_x, old_x) + 0.04 * np.eye(3)
            self.b = 0.998 * self.b + old_x * y

        pred = 0.0
        if self.n > 40:
            beta = np.linalg.solve(self.A, self.b)
            pred = float(beta.dot(x))
            cap = 0.5 * spread + 2.0 * sigma
            pred = max(-cap, min(cap, pred))

        shock = self._update_event(mid, sigma)

        target = 0
        if self.rebound and self.event_dir != 0:
            target = -self.event_dir * int(0.4 * self.max_pos)

        orders = []
        aggressive = False
        buy_room = self.max_pos - pos
        sell_room = self.max_pos + pos
        cross = max(2.0 * tick, 0.5 * sigma)

        # Cut inventory that is on the wrong side of a violent move
        if shock < 0 and pos > 10:
            left = pos - 10
            while left > 0 and len(orders) < 3:
                q = min(self.max_qty, left)
                orders.append(self._limit("sell", self._floor(bb - cross), q))
                left -= q
                sell_room -= q
            aggressive = True
        elif shock > 0 and pos < -10:
            left = -pos - 10
            while left > 0 and len(orders) < 3:
                q = min(self.max_qty, left)
                orders.append(self._limit("buy", self._ceil(ba + cross), q))
                left -= q
                buy_room -= q
            aggressive = True
        # Build the post-shock rebound position once the move has turned
        elif target > 0 and pos < target and spread < 4.0 * self.spread_avg:
            q = min(self.max_qty, target - pos, buy_room)
            if q > 0:
                orders.append(self._limit("buy", ba, q))
                buy_room -= q
                aggressive = True
        elif target < 0 and pos > target and spread < 4.0 * self.spread_avg:
            q = min(self.max_qty, pos - target, sell_room)
            if q > 0:
                orders.append(self._limit("sell", bb, q))
                sell_room -= q
                aggressive = True
        # Take liquidity only when the predicted move clearly pays for it
        elif self.n > 300 and shock == 0:
            need = 0.5 * spread + tick + 0.5 * sigma
            if pred > need and pos < self.soft_pos // 2:
                q = min(self.max_qty, buy_room)
                orders.append(self._limit("buy", ba, q))
                buy_room -= q
                aggressive = True
            elif pred < -need and pos > -self.soft_pos // 2:
                q = min(self.max_qty, sell_room)
                orders.append(self._limit("sell", bb, q))
                sell_room -= q
                aggressive = True

        self.sent_aggressive = aggressive
        if aggressive:
            return orders[: self.max_orders]

        # Passive quotes around an inventory-adjusted reservation price
        inv = (pos - target) / float(self.max_pos)
        skew = inv * (3.0 * tick + 2.0 * sigma + 0.5 * self.spread_avg)
        fair = mid + pred - skew
        half = max(tick, 0.6 * sigma) + self.widen * tick

        bid = min(self._floor(fair - half), bb + tick, ba - tick)
        ask = max(self._ceil(fair + half), ba - tick, bb + tick)

        # With a wide spread, do not let our own quotes meet
        if ask - bid < tick * 0.99:
            if inv > 0:
                bid = ask - tick
            else:
                ask = bid + tick
        bid = self._floor(bid)
        ask = self._ceil(ask)

        quote_bid = shock >= 0
        quote_ask = shock <= 0
        if self.event_dir < 0 and not self.rebound and pos >= 0:
            quote_bid = False
        if self.event_dir > 0 and not self.rebound and pos <= 0:
            quote_ask = False

        bid_cap = min(buy_room, max(0, self.soft_pos - pos))
        ask_cap = min(sell_room, max(0, self.soft_pos + pos))
        step = max(tick, self._ceil(0.5 * sigma))

        # Extra size at the front level on the inventory-reducing side
        bid_offsets = [0.0, step, 2.0 * step]
        ask_offsets = [0.0, step, 2.0 * step]
        if pos - target < -25:
            bid_offsets = [0.0, 0.0, step]
        elif pos - target > 25:
            ask_offsets = [0.0, 0.0, step]

        if quote_bid:
            for off in bid_offsets:
                q = min(self.max_qty, bid_cap)
                p = self._floor(bid - off)
                if q <= 0 or p <= 0:
                    break
                orders.append(self._limit("buy", p, q))
                bid_cap -= q
        if quote_ask:
            for off in ask_offsets:
                q = min(self.max_qty, ask_cap)
                if q <= 0:
                    break
                orders.append(self._limit("sell", self._ceil(ask + off), q))
                ask_cap -= q

        return orders[: self.max_orders]
