import math
import numpy as np


class Strategy:
    """
    Retail momentum day trader, Seoul 2021, trading from a phone between shifts.

    How they trade:
      - Checks the app in bursts (break time, commute), then disappears for a while.
      - Long only. Retail shorting was effectively off-limits in Korea in 2021,
        so a falling chart means "stay out", never "short it".
      - Hunts for surges: price breaking the recent high, a burst of volume,
        and the tape full of buyers. Chases with market orders because a phone
        tap at the current price is how you catch the move.
      - Scales in quickly, goes fairly big when conviction is high.
      - Hard stop around -2%, takes profit near +3 to 4%, trails the peak once green.
      - Before putting the phone away: takes profit if green and cuts if clearly red.
        If only slightly red, holds and hopes.
      - After a stop-out, sits on their hands for a bit. Sometimes the FOMO wins anyway.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # attention state (phone sessions)
        self.active = True
        self.state_left = int(np.random.randint(30, 80))

        # trade bookkeeping
        self.avg_entry = None
        self.peak = None
        self.last_pos = 0
        self.cooldown = 0

        # rolling memory of prices (more than the 50-trade window)
        self.mids = []

        # risk/target params (in fractions)
        self.stop_loss = 0.02
        self.take_profit = 0.035
        self.trail = 0.015
        self.trail_arm = 0.012

    # ---------- helpers ----------
    def _ref_price(self, obs):
        mid = obs.get("mid", None)
        try:
            mid = float(mid)
        except Exception:
            mid = None
        if mid is None or not math.isfinite(mid) or mid <= 0:
            tp = obs.get("trade_prices") or []
            if tp:
                mid = float(tp[-1])
            else:
                return None
        return mid

    def _orders_for_qty(self, side, qty):
        orders = []
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            qty -= q
        return orders

    def _update_attention(self):
        self.state_left -= 1
        just_leaving = False
        if self.state_left <= 0:
            if self.active:
                self.active = False
                self.state_left = int(np.random.randint(40, 140))  # back on shift
            else:
                self.active = True
                self.state_left = int(np.random.randint(25, 80))   # break time, phone out
        elif self.active and self.state_left == 1:
            just_leaving = True
        return just_leaving

    def _update_bookkeeping(self, pos, price):
        prev = self.last_pos
        if pos <= 0:
            self.avg_entry = None
            self.peak = None
        else:
            if prev <= 0 or self.avg_entry is None:
                self.avg_entry = price
                self.peak = price
            elif pos > prev:
                added = pos - prev
                self.avg_entry = (self.avg_entry * prev + price * added) / pos
            self.peak = max(self.peak if self.peak is not None else price, price)
        self.last_pos = pos

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        price = self._ref_price(obs)
        if price is None:
            return []

        pos = int(obs.get("position", 0))
        self.mids.append(price)
        if len(self.mids) > 300:
            self.mids = self.mids[-300:]

        self._update_bookkeeping(pos, price)
        if self.cooldown > 0:
            self.cooldown -= 1

        just_leaving = self._update_attention()

        # Phone is in the locker. No orders. Whatever is held, is held.
        if not self.active:
            return []

        best_bid = obs.get("best_bid", price)
        try:
            best_bid = float(best_bid)
            if not math.isfinite(best_bid) or best_bid <= 0:
                best_bid = price
        except Exception:
            best_bid = price

        # ----- manage an open long first -----
        if pos > 0 and self.avg_entry:
            pnl = (best_bid - self.avg_entry) / self.avg_entry
            from_peak = (self.peak - best_bid) / self.peak if self.peak else 0.0

            # hard stop: the line on the sticky note
            if pnl <= -self.stop_loss:
                self.cooldown = int(np.random.randint(10, 30))
                return self._orders_for_qty("sell", pos)

            # take profit: "익절은 항상 옳다" (taking profit is always right)
            if pnl >= self.take_profit:
                return self._orders_for_qty("sell", pos)

            # trailing once nicely green
            peak_gain = (self.peak - self.avg_entry) / self.avg_entry if self.peak else 0.0
            if peak_gain >= self.trail_arm and from_peak >= self.trail:
                return self._orders_for_qty("sell", pos)

            # break is over: lock green, cut clearly red, hold small red and hope
            if just_leaving:
                if pnl > 0.002 or pnl < -0.01:
                    return self._orders_for_qty("sell", pos)
                return []

            # momentum died while watching: tape turned to sellers and price below entry
            sig = self._signals(obs)
            if sig is not None and sig["imb"] < -0.4 and sig["ret_short"] < 0 and pnl < 0:
                return self._orders_for_qty("sell", pos)

        # ----- look for a new surge to chase -----
        if just_leaving:
            return []  # not opening anything right before going back to work

        sig = self._signals(obs)
        if sig is None:
            return []

        breakout = sig["breakout"]
        imb = sig["imb"]
        vol_surge = sig["vol_surge"]
        ret_short = sig["ret_short"]
        spread_ok = sig["spread_rel"] < 0.004

        fomo = (self.cooldown > 0 and np.random.rand() < 0.03)
        can_trade = self.cooldown == 0 or fomo

        if not (can_trade and spread_ok):
            return []

        strong = breakout and imb > 0.25 and vol_surge > 1.3 and ret_short > 0
        very_strong = strong and imb > 0.5 and vol_surge > 2.0

        if not strong:
            return []

        target = self.max_pos if very_strong else int(self.max_pos * 0.6)
        # don't keep chasing a move that's already run far past the average entry
        if pos > 0 and self.avg_entry and price > self.avg_entry * 1.02:
            return []

        add = target - max(pos, 0)
        if add <= 0:
            return []
        # tap the buy button a few times, not everything in one go
        add = min(add, self.max_qty * (4 if very_strong else 2))
        return self._orders_for_qty("buy", add)

    def _signals(self, obs):
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        n = min(len(tp), len(tv))
        if n < 15 or len(self.mids) < 20:
            return None
        tp = np.asarray(tp[-n:], dtype=float)
        tv = np.asarray(tv[-n:], dtype=float)

        price = self.mids[-1]

        # breakout over the recent high (excluding the last few prints)
        lookback = self.mids[-60:-3] if len(self.mids) > 23 else self.mids[:-3]
        recent_high = max(max(lookback), float(np.max(tp[:-5]))) if len(lookback) else float(np.max(tp[:-5]))
        breakout = price > recent_high + self.tick * 0.5 or float(tp[-1]) > recent_high

        # buyer/seller imbalance over the latest prints
        k = min(15, n)
        recent = tv[-k:]
        tot = float(np.sum(np.abs(recent)))
        imb = float(np.sum(recent)) / tot if tot > 0 else 0.0

        # volume surge: latest prints vs the earlier window
        older = np.abs(tv[:-k])
        base = float(np.mean(older)) if older.size > 0 else float(np.mean(np.abs(tv)))
        cur = float(np.mean(np.abs(recent)))
        vol_surge = cur / base if base > 0 else 1.0

        # short-term return
        past = self.mids[-10] if len(self.mids) >= 10 else self.mids[0]
        ret_short = (price - past) / past if past > 0 else 0.0

        spread = obs.get("spread", 0.0)
        try:
            spread = float(spread)
            if not math.isfinite(spread):
                spread = 1.0
        except Exception:
            spread = 1.0
        spread_rel = spread / price if price > 0 else 1.0

        return {
            "breakout": bool(breakout),
            "imb": imb,
            "vol_surge": vol_surge,
            "ret_short": ret_short,
            "spread_rel": spread_rel,
        }
