import math
import numpy as np


class Strategy:
    """
    Short-vol book, translated to a single stock.
    Calm tape: sell the range on both sides, layer in, collect the coins.
    Nervous tape: only trade to get smaller.
    Steamroller: hit market orders until flat, stand aside, come back when
    realized vol has actually died down.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # volatility measurement
        self.warmup = 20
        self.fast_a = 2.0 / (6 + 1)
        self.slow_a = 2.0 / (150 + 1)
        self.fast_var = None
        self.slow_var = None
        self.vol_floor = 0.5 * self.tick

        # the "strike" we sell the range around
        self.anchor = None
        self.anchor_a = 2.0 / (40 + 1)
        self.spread_avg = None

        # alarm levels, as multiples of normal volatility
        self.caution_ratio = 1.6
        self.panic_ratio = 2.6
        self.calm_ratio = 1.25
        self.jump_mult = 5.0
        self.trend_len = 8
        self.trend_mult = 3.5
        self.loss_mult = 6.0

        # state
        self.mids = []
        self.equity = []
        self.panic = False
        self.cooldown = 0
        self.cooldown_len = 25
        self.reentry = 1.0
        self.n = 0

    # ---------- helpers ----------

    def _limit(self, side, price, qty):
        return {"side": side, "type": "limit",
                "price": round(price, 2), "qty": int(qty)}

    def _flatten(self, pos):
        """Everything goes, at once, at market."""
        orders = []
        left = abs(pos)
        side = "sell" if pos > 0 else "buy"
        while left > 0 and len(orders) < self.max_orders:
            q = min(left, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            left -= q
        return orders

    def _update(self, mid, spread, eq):
        self.n += 1
        if self.mids:
            d2 = (mid - self.mids[-1]) ** 2
            if self.n <= self.warmup or self.slow_var is None:
                hist = np.diff(np.array(self.mids + [mid]))
                v = float(np.mean(hist ** 2))
                self.fast_var = v
                self.slow_var = v
            else:
                self.fast_var += self.fast_a * (d2 - self.fast_var)
                # clip so that a spike does not become the new "normal"
                cap = 6.0 * max(self.slow_var, self.vol_floor ** 2)
                self.slow_var += self.slow_a * (min(d2, cap) - self.slow_var)

        self.mids.append(mid)
        if len(self.mids) > 60:
            self.mids.pop(0)

        if self.anchor is None:
            self.anchor = mid
            self.spread_avg = spread
        else:
            self.anchor += self.anchor_a * (mid - self.anchor)
            s = min(spread, 3.0 * max(self.spread_avg, self.tick))
            self.spread_avg += 0.02 * (s - self.spread_avg)

        self.equity.append(eq)
        if len(self.equity) > 60:
            self.equity.pop(0)

    def _steamroller(self, mid, spread, fast, slow):
        if fast > self.panic_ratio * slow:
            return True
        if len(self.mids) >= 2:
            if abs(mid - self.mids[-2]) > self.jump_mult * slow + self.tick:
                return True
        if len(self.mids) > self.trend_len:
            move = abs(mid - self.mids[-1 - self.trend_len])
            limit = self.trend_mult * slow * math.sqrt(self.trend_len)
            if move > limit + self.tick:
                return True
        if spread > 4.0 * max(self.spread_avg, self.tick) + 2 * self.tick:
            return True
        drawdown = max(self.equity) - self.equity[-1]
        if drawdown > self.loss_mult * slow * self.max_pos:
            return True
        return False

    # ---------- main ----------

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        pos = int(obs.get("position", 0) or 0)
        cash = float(obs.get("cash", 0.0) or 0.0)

        # no two-sided market: that is not a quiet tape
        if mid is None or bid is None or ask is None:
            return self._flatten(pos)
        mid, bid, ask = float(mid), float(bid), float(ask)
        if not (math.isfinite(mid) and math.isfinite(bid)
                and math.isfinite(ask)) or bid <= 0 or ask <= bid:
            return self._flatten(pos)

        spread = ask - bid
        self._update(mid, spread, cash + pos * mid)

        if self.n < self.warmup:
            return []

        slow = max(math.sqrt(self.slow_var), self.vol_floor)
        fast = max(math.sqrt(self.fast_var), self.vol_floor)
        ratio = fast / slow

        # ---- the steamroller ----
        if self._steamroller(mid, spread, fast, slow):
            self.panic = True
            self.cooldown = self.cooldown_len
            self.equity = [self.equity[-1]]
            return self._flatten(pos)

        if self.panic:
            if pos != 0:
                return self._flatten(pos)
            self.cooldown -= 1
            if self.cooldown > 0 or ratio > self.calm_ratio:
                return []
            # calm again: sell the leftover fear, starting at half size
            self.panic = False
            self.reentry = 0.5
            self.anchor = mid
            self.equity = [cash]

        self.reentry = min(1.0, self.reentry + 0.01)

        # ---- collecting coins ----
        inv = pos / float(self.max_pos)

        # lean toward the middle of the range, but not stubbornly
        pull = 0.25 * (self.anchor - mid)
        pull = max(-1.0 * slow, min(1.0 * slow, pull))
        skew = inv * max(1.5 * slow, 1.5 * self.tick)
        fair = mid + pull - skew

        half = max(self.tick, 0.5 * spread - self.tick, 0.7 * slow)
        if ratio > 1.0:
            half *= min(ratio, 2.0)
        gap = max(self.tick, 0.8 * slow)

        # one-sided flow: do not stand in front of it
        flow = 0.0
        vols = obs.get("trade_volumes") or []
        if len(vols) >= 10:
            recent = np.array(vols[-20:], dtype=float)
            total = float(np.sum(np.abs(recent)))
            if total > 0:
                flow = float(np.sum(recent)) / total

        size = self.max_qty * self.reentry
        bid_size = size
        ask_size = size
        if flow < -0.6:
            bid_size *= 0.5
        elif flow > 0.6:
            ask_size *= 0.5

        # nervous tape: only quotes that make the book smaller
        cautious = ratio > self.caution_ratio
        buy_room = self.max_pos - pos
        sell_room = self.max_pos + pos
        if cautious:
            buy_room = max(0, -pos)
            sell_room = max(0, pos)

        orders = []
        levels = min(4, self.max_orders // 2)
        eps = 1e-6
        last_b = None
        last_a = None
        for i in range(levels):
            pb = math.floor((fair - half - i * gap) / self.tick + eps) * self.tick
            pa = math.ceil((fair + half + i * gap) / self.tick - eps) * self.tick
            # stay passive: we are paid the spread, we do not pay it
            pb = min(pb, ask - self.tick)
            pa = max(pa, bid + self.tick)
            if last_b is not None:
                pb = min(pb, last_b - self.tick)
            if last_a is not None:
                pa = max(pa, last_a + self.tick)
            last_b, last_a = pb, pa

            qb = min(int(round(bid_size)), self.max_qty, buy_room)
            qa = min(int(round(ask_size)), self.max_qty, sell_room)
            if qb > 0 and pb > 0:
                orders.append(self._limit("buy", pb, qb))
                buy_room -= qb
            if qa > 0:
                orders.append(self._limit("sell", pa, qa))
                sell_room -= qa

        return orders[:self.max_orders]
