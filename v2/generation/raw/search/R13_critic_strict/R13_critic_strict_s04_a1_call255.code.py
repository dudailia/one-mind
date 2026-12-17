# Strategy: Medium-horizon volatility-confirmed channel-breakout trend follower that goes with 60-step Donchian breakouts of the mid (scaled by short/long realized-volatility expansion), exits on a trailing half-channel stop, and steers toward its target with improving limit orders, market orders on fresh breakouts, and small forced trades to stay active.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.cap = 400
        self.W = 60          # breakout channel length
        self.Ws = 30         # trailing stop channel length
        self.regime = 0      # +1 long trend, -1 short trend, 0 flat
        self.last_pos = 0
        self.idle = 0
        self.last_mid = None

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        mid = obs.get("mid", None)
        if mid is None or not np.isfinite(mid) or mid <= 0:
            mid = self.last_mid
        if mid is None:
            return []
        mid = float(mid)
        self.last_mid = mid

        pos = int(obs.get("position", 0))
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        self.mids.append(mid)
        if len(self.mids) > self.cap:
            self.mids = self.mids[-self.cap:]
        n = len(self.mids)
        if n < 8:
            return []

        arr = np.asarray(self.mids, dtype=float)
        W = min(self.W, n - 1)
        Ws = max(3, min(self.Ws, n - 1))
        window = arr[-W - 1:-1]
        hi = float(window.max())
        lo = float(window.min())
        width = max(hi - lo, 4 * self.tick)
        center = 0.5 * (hi + lo)
        swin = arr[-Ws - 1:-1]
        s_hi = float(swin.max())
        s_lo = float(swin.min())

        fresh = False
        if mid > hi and self.regime <= 0:
            self.regime = 1
            fresh = True
        elif mid < lo and self.regime >= 0:
            self.regime = -1
            fresh = True
        elif self.regime == 1 and mid < s_lo:
            self.regime = 0
        elif self.regime == -1 and mid > s_hi:
            self.regime = 0

        # volatility expansion factor
        d = np.diff(arr)
        sv = float(np.std(d[-15:])) if len(d) >= 5 else 0.0
        lv = float(np.std(d[-150:])) if len(d) >= 5 else 0.0
        ratio = sv / lv if lv > 1e-12 else 1.0
        vf = min(1.5, max(0.5, ratio))

        loc = (mid - center) / (0.5 * width)
        loc = max(-1.5, min(1.5, loc)) / 1.5

        signal = (0.6 * self.regime + 0.4 * loc) * vf
        signal = max(-1.0, min(1.0, signal))
        target = int(round(signal * self.max_pos * 0.85))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        bb = obs.get("best_bid", None)
        ba = obs.get("best_ask", None)
        have_book = (bb is not None and ba is not None and np.isfinite(bb)
                     and np.isfinite(ba) and bb > 0 and ba > 0 and ba > bb)

        orders = []

        def add(side, typ, qty, price=None):
            qty = int(min(self.max_qty, max(0, qty)))
            if qty <= 0 or len(orders) >= self.max_orders:
                return
            o = {"side": side, "type": typ, "qty": qty}
            if typ == "limit":
                o["price"] = self._rp(price)
            orders.append(o)

        side = "buy" if diff > 0 else "sell"
        absd = abs(diff)

        if absd > 0:
            if fresh or absd >= 25:
                # aggressive: market orders, up to 3 clips
                rem = min(absd, 3 * self.max_qty)
                while rem > 0 and len(orders) < self.max_orders:
                    q = min(rem, self.max_qty)
                    add(side, "market", q)
                    rem -= q
            else:
                mq = 0
                if absd >= 10 or self.idle >= 2:
                    mq = min(absd, max(2, absd // 3))
                    add(side, "market", mq)
                rem = absd - mq
                if rem > 0:
                    if have_book:
                        spread = ba - bb
                        if side == "buy":
                            px = bb + self.tick if spread > 1.5 * self.tick else bb
                        else:
                            px = ba - self.tick if spread > 1.5 * self.tick else ba
                    else:
                        px = mid
                    while rem > 0 and len(orders) < self.max_orders:
                        q = min(rem, self.max_qty)
                        add(side, "limit", q, px)
                        rem -= q
        else:
            # at target: keep active with a tiny trade in trend direction or toward flat
            if self.idle >= 2:
                if self.regime != 0:
                    s = "buy" if self.regime > 0 else "sell"
                    if (s == "buy" and pos < self.max_pos) or (s == "sell" and pos > -self.max_pos):
                        add(s, "market", 1)
                elif pos != 0:
                    add("sell" if pos > 0 else "buy", "market", 1)
                else:
                    add("buy" if loc >= 0 else "sell", "market", 1)
            elif have_book:
                # small passive two-sided pull toward target zone
                add("buy", "limit", 1, bb)
                add("sell", "limit", 1, ba)

        return orders
