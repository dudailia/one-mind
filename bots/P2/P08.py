import math
import numpy as np


class Strategy:
    """
    Ring jobber, Bombay 1992.
    The price is moved by the big operator, not by the balance sheet.
    Watch the tape: when volume suddenly swells and the buying is one-sided,
    the operator is loading. Buy behind him with everything you can carry.
    The moment the tape turns, when the selling shows up or the volume churns
    and the price stops going up, he is distributing. Get out first, don't argue.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # the jobber's notebook
        self.prev_tape = []
        self.flow = []      # signed volume per step
        self.absvol = []    # gross volume per step
        self.mids = []
        self.hist_len = 400

        self.vol_base = None   # what "normal" volume looks like in this counter
        self.warmup = 25

        # position book
        self.side = 0
        self.entry_px = 0.0
        self.entry_step = 0
        self.peak = 0.0
        self.trough = 0.0
        self.last_extreme_step = 0
        self.cooldown_until = 0

        # how hard to ride
        self.long_cap = self.max_pos              # full borrowed money behind bull operators
        self.short_cap = max(1, self.max_pos // 2)  # bear cartels are rarer; ride lighter
        self.add_per_tick = 4 * self.max_qty

    # ------------------------------------------------------------ tape reading
    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_tape
        self.prev_tape = cur
        if not prev:
            return cur
        n = len(prev)
        for k in range(n + 1):
            if prev[k:] == cur[: n - k]:
                return cur[n - k:]
        return cur

    def _push(self, arr, v):
        arr.append(v)
        if len(arr) > self.hist_len:
            del arr[0]

    def _orders(self, side, qty, price=None):
        out = []
        qty = int(qty)
        while qty > 0 and len(out) < self.max_orders:
            q = min(qty, self.max_qty)
            if price is None:
                out.append({"side": side, "type": "market", "qty": q})
            else:
                out.append({"side": side, "type": "limit", "price": round(price, 2), "qty": q})
            qty -= q
        return out

    # ------------------------------------------------------------ main loop
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if mid is None or not math.isfinite(mid) or mid <= 0:
            return []
        have_book = (bb is not None and ba is not None and
                     math.isfinite(bb) and math.isfinite(ba) and ba > bb > 0)

        new = self._new_trades(obs.get("trade_prices", []) or [], obs.get("trade_volumes", []) or [])
        f = float(sum(v for _, v in new))
        a = float(sum(abs(v) for _, v in new))
        self._push(self.flow, f)
        self._push(self.absvol, a)
        self._push(self.mids, float(mid))

        # baseline of normal activity (slow EMA, updated with clipped value so a
        # single burst doesn't redefine "normal")
        if self.vol_base is None:
            self.vol_base = max(a, 1.0)
        else:
            clip = min(a, 4.0 * self.vol_base + 1.0)
            self.vol_base = 0.97 * self.vol_base + 0.03 * clip
        base = max(self.vol_base, 1e-6)

        if len(self.mids) < self.warmup:
            return []

        # volatility per step
        m = np.asarray(self.mids[-60:], dtype=float)
        d = np.diff(m)
        sigma = float(np.std(d)) if len(d) > 2 else self.tick
        sigma = max(sigma, self.tick)

        # tape signals
        surge = (sum(self.absvol[-3:]) / 3.0) / base
        g5 = sum(self.absvol[-5:])
        imb5 = sum(self.flow[-5:]) / g5 if g5 > 0 else 0.0
        g3 = sum(self.absvol[-3:])
        imb3 = sum(self.flow[-3:]) / g3 if g3 > 0 else 0.0
        move5 = (self.mids[-1] - self.mids[-6]) / sigma if len(self.mids) > 6 else 0.0
        move3 = (self.mids[-1] - self.mids[-4]) / sigma if len(self.mids) > 4 else 0.0

        # book: is someone stacking the bids?
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []
        bd = float(sum(q for _, q in bids[:5]))
        ad = float(sum(q for _, q in asks[:5]))
        book_imb = (bd - ad) / (bd + ad) if (bd + ad) > 0 else 0.0

        buy_px = (ba + 2 * self.tick) if have_book else None
        sell_px = (bb - 2 * self.tick) if have_book else None

        # sync state with actual position
        if pos == 0 and self.side != 0:
            self.side = 0
        if pos > 0 and self.side <= 0:
            self.side, self.entry_px, self.entry_step = 1, mid, step
            self.peak, self.last_extreme_step = mid, step
        if pos < 0 and self.side >= 0:
            self.side, self.entry_px, self.entry_step = -1, mid, step
            self.trough, self.last_extreme_step = mid, step

        orders = []

        # ================= LONG: riding behind the bull operator
        if self.side == 1:
            if mid > self.peak:
                self.peak = mid
                self.last_extreme_step = step
            trail = max(6.0 * sigma, 3 * self.tick)
            hard = max(8.0 * sigma, 4 * self.tick)
            in_profit = mid > self.entry_px + 2 * sigma
            distributing = imb3 < -0.35 and g3 > 0.5 * base
            churning = surge > 2.0 and abs(imb5) < 0.15 and move5 <= 0 and in_profit
            stalled = step - self.last_extreme_step > 120
            stopped = mid < self.peak - trail or mid < self.entry_px - hard
            if distributing or churning or stalled or stopped:
                orders = self._orders("sell", pos)  # out, at the market, no questions
                self.side = 0
                self.cooldown_until = step + 15
                return orders
            # still loading? pile on behind him
            if surge > 1.5 and imb5 > 0.4 and move3 > 0 and pos < self.long_cap:
                q = min(self.add_per_tick, self.long_cap - pos)
                orders = self._orders("buy", q, buy_px)
            return orders

        # ================= SHORT: following a bear cartel's hammering
        if self.side == -1:
            if mid < self.trough:
                self.trough = mid
                self.last_extreme_step = step
            trail = max(5.0 * sigma, 3 * self.tick)
            hard = max(7.0 * sigma, 4 * self.tick)
            in_profit = mid < self.entry_px - 2 * sigma
            covering = imb3 > 0.35 and g3 > 0.5 * base
            churning = surge > 2.0 and abs(imb5) < 0.15 and move5 >= 0 and in_profit
            stalled = step - self.last_extreme_step > 100
            stopped = mid > self.trough + trail or mid > self.entry_px + hard
            if covering or churning or stalled or stopped:
                orders = self._orders("buy", -pos)
                self.side = 0
                self.cooldown_until = step + 15
                return orders
            if surge > 1.8 and imb5 < -0.5 and move3 < 0 and -pos < self.short_cap:
                q = min(self.add_per_tick // 2, self.short_cap + pos)
                orders = self._orders("sell", q, sell_px)
            return orders

        # ================= FLAT: watching the ring for the big man
        if step < self.cooldown_until:
            return []

        # operator buying: unusual volume, one-sided, price lifting
        if surge > 2.0 and imb5 > 0.5 and move5 > 1.0 and book_imb > -0.3:
            strength = min(1.0, (surge - 2.0) / 3.0 + (imb5 - 0.5))
            q = int(self.add_per_tick * (0.5 + 0.5 * strength))
            q = max(self.max_qty, min(q, self.long_cap))
            orders = self._orders("buy", q, buy_px)
            self.side = 1
            self.entry_px = ba if have_book else mid
            self.entry_step = step
            self.peak = mid
            self.last_extreme_step = step
            return orders

        # bear cartel hammering: stricter, lighter
        if surge > 2.5 and imb5 < -0.6 and move5 < -1.5 and book_imb < 0.3:
            q = min(2 * self.max_qty, self.short_cap)
            orders = self._orders("sell", q, sell_px)
            self.side = -1
            self.entry_px = bb if have_book else mid
            self.entry_step = step
            self.trough = mid
            self.last_extreme_step = step
            return orders

        return []
