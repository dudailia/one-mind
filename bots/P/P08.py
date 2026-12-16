import math
import numpy as np


class Strategy:
    """
    Bombay ring jobber, 1992.
    "When the big man buys, you don't ask why, you buy behind him."

    Fundamentals don't matter here. A few operators move the scrip.
    We watch the tape for unusual volume with buyers lifting offers,
    jump in behind them with full size, ride the move, and dump
    everything the moment the tape shows they are distributing
    (heavy volume with sellers hitting bids, or volume without price
    progress). Long only: we follow operator buying, we don't fight it.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_trades = []

        # tape EMAs (per step)
        self.vol_fast = 0.0
        self.vol_slow = 0.0
        self.buy_fast = 0.0
        self.sell_fast = 0.0
        self.seeded = False

        # price stats
        self.mids = []
        self.move_ema = 0.0

        # position bookkeeping
        self.entry_price = None
        self.peak = None
        self.hold = 0
        self.cooldown = 0
        self.conviction = 0.0

        self.warmup = 25

    # ---------- tape reading ----------
    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        self.prev_trades = cur
        if not prev:
            return []
        n = len(prev)
        m = len(cur)
        for s in range(0, n + 1):
            k = n - s
            if k > m:
                continue
            if prev[s:] == cur[:k]:
                return cur[k:]
        return cur

    def _chunks(self, side, qty, mtype="market", price=None, limit_orders=None):
        orders = []
        cap = self.max_orders if limit_orders is None else limit_orders
        while qty > 0 and len(orders) < cap:
            q = min(self.max_qty, qty)
            o = {"side": side, "type": mtype, "qty": int(q)}
            if mtype == "limit":
                o["price"] = round(price, 2)
            orders.append(o)
            qty -= q
        return orders

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        step = obs.get("step", 0)
        mid = float(obs.get("mid", 0.0) or 0.0)
        best_bid = float(obs.get("best_bid", mid) or mid)
        best_ask = float(obs.get("best_ask", mid) or mid)
        pos = int(obs.get("position", 0))
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []

        new = self._new_trades(obs.get("trade_prices", []) or [],
                               obs.get("trade_volumes", []) or [])

        buy_v = 0.0
        sell_v = 0.0
        for _, v in new:
            if v > 0:
                buy_v += v
            else:
                sell_v -= v
        tot_v = buy_v + sell_v

        if not self.seeded:
            self.vol_slow = max(tot_v, 1.0)
            self.vol_fast = tot_v
            self.seeded = True
        else:
            self.vol_fast = 0.3 * tot_v + 0.7 * self.vol_fast
            self.vol_slow = 0.03 * tot_v + 0.97 * self.vol_slow
        self.buy_fast = 0.3 * buy_v + 0.7 * self.buy_fast
        self.sell_fast = 0.3 * sell_v + 0.7 * self.sell_fast

        if mid <= 0:
            return []

        if self.mids:
            self.move_ema = 0.1 * abs(mid - self.mids[-1]) + 0.9 * self.move_ema
        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-200:]

        if step < self.warmup or len(self.mids) < 10:
            return []

        vol_ratio = self.vol_fast / max(self.vol_slow, 1e-9)
        flow = self.buy_fast + self.sell_fast
        buy_frac = self.buy_fast / flow if flow > 0 else 0.5
        sell_frac = 1.0 - buy_frac if flow > 0 else 0.5

        mom5 = mid - self.mids[-6]
        mom15 = mid - self.mids[-16] if len(self.mids) >= 16 else mom5
        unit = max(self.move_ema, self.tick * 2)

        bid_depth = sum(q for _, q in bids[:5])
        ask_depth = sum(q for _, q in asks[:5])
        book_tilt = (bid_depth - ask_depth) / max(bid_depth + ask_depth, 1)

        orders = []

        if self.cooldown > 0:
            self.cooldown -= 1

        # ---------- holding: watch for distribution ----------
        if pos > 0:
            self.hold += 1
            if self.entry_price is None:
                self.entry_price = mid
            self.peak = mid if self.peak is None else max(self.peak, mid)

            distributing = (vol_ratio > 1.3 and sell_frac > 0.58)
            churning = (vol_ratio > 1.8 and mom5 <= 0 and sell_frac > 0.48)
            trail_hit = mid < self.peak - 4.0 * unit
            hard_stop = mid < self.entry_price - 5.0 * unit
            gone_quiet = (self.hold > 30 and vol_ratio < 0.8 and mom15 <= 0)

            if distributing or churning or trail_hit or hard_stop:
                # Big man is selling. Out, now, no questions.
                orders = self._chunks("sell", pos, "market")
                self.cooldown = 15
                self.entry_price = None
                self.peak = None
                self.hold = 0
                self.conviction = 0.0
                return orders

            if gone_quiet:
                # Operator has gone home; ease out at the bid side.
                q = min(pos, 3 * self.max_qty)
                orders = self._chunks("sell", q, "limit", price=best_bid,
                                      limit_orders=3)
                if pos - q <= 0:
                    self.entry_price = None
                    self.peak = None
                    self.hold = 0
                return orders

            # Still buying behind him? Pyramid on confirmation.
            if (vol_ratio > 1.5 and buy_frac > 0.6 and mom5 > 0
                    and mid > self.entry_price and pos < self.max_pos):
                add = min(self.max_pos - pos, 2 * self.max_qty)
                orders = self._chunks("sell" if False else "buy", add, "market")
                # move average entry up
                self.entry_price = (self.entry_price * pos + best_ask * add) / (pos + add)
            return orders

        if pos < 0:
            # never meant to be short; flatten
            return self._chunks("buy", -pos, "market")

        # ---------- flat: wait for the big man ----------
        self.entry_price = None
        self.peak = None
        self.hold = 0

        if self.cooldown > 0:
            return []

        signal = (vol_ratio > 1.8 and buy_frac > 0.62 and mom5 > 0
                  and mom15 >= 0)
        if signal:
            conv = 0.0
            conv += min((vol_ratio - 1.8) / 2.0, 1.0)
            conv += min((buy_frac - 0.62) / 0.25, 1.0)
            conv += 0.5 if book_tilt > 0.1 else 0.0
            conv += 0.5 if mom5 > 2 * unit else 0.0
            frac = 0.4 + 0.2 * conv  # 40% to 100% of limit, borrowed money
            target = int(min(self.max_pos, max(self.max_qty, round(frac * self.max_pos))))
            orders = self._chunks("buy", target, "market")
            self.entry_price = best_ask
            self.peak = mid
            self.hold = 0
            self.conviction = conv
            return orders

        # Early whisper: volume picking up with buyers, bids stacking —
        # put a bid in at the touch to get in cheap before the rush.
        if vol_ratio > 1.3 and buy_frac > 0.58 and book_tilt > 0.2 and mom5 >= 0:
            price = best_bid + self.tick if best_ask - best_bid > self.tick else best_bid
            return self._chunks("buy", 2 * self.max_qty, "limit", price=price,
                                limit_orders=2)

        return []
