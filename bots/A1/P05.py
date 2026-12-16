import math
import numpy as np


class Strategy:
    """
    The 1929 storefront tape-reader on margin.

    He sits in front of the ticker and watches prints go by. He doesn't care
    about value. He cares whether the tape is "acting well": prices making new
    highs on heavy buying. When it breaks out, he gets in with a market order,
    because a man who haggles over an eighth misses the move. When it keeps
    going, he pyramids, using paper profits as margin to buy more. When it turns
    against him, the trailing stop does the selling for him. If his equity takes
    a beating, it is a margin call: everything gets dumped, and he goes back to
    watching the board until his nerve returns. He'll short a stock that is
    "acting badly", like the bear raiders did, but with less heart than he goes long.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.hist_len = 300

        self.breakout_lb = 20  # the "range" the tape must clear
        self.vol_lb = 50
        self.tape_lb = 20      # prints to read for buying/selling pressure

        self.entry_lot = 20
        self.pyramid_lot = 20
        self.short_cap = int(self.max_pos * 0.6)  # less nerve on the short side

        # state for the current campaign
        self.side = 0              # +1 long, -1 short, 0 flat
        self.last_add_price = None
        self.extreme = None        # best price seen since entry
        self.entry_step = -1

        # margin / nerve
        self.start_equity = None
        self.peak_equity = None
        self.cooldown_until = -1

    # ------------------------------------------------------------------
    def _chunk(self, side, qty):
        orders = []
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            qty -= q
        return orders

    def _flatten(self, position):
        if position > 0:
            return self._chunk("sell", position)
        if position < 0:
            return self._chunk("buy", -position)
        return []

    def _reset_campaign(self):
        self.side = 0
        self.last_add_price = None
        self.extreme = None
        self.entry_step = -1

    # ------------------------------------------------------------------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            return []

    def _decide(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        mid = obs.get("mid", None)
        bb = obs.get("best_bid", None)
        ba = obs.get("best_ask", None)

        if mid is None or not np.isfinite(mid) or mid <= 0:
            if bb and ba and bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            else:
                return []
        mid = float(mid)

        self.mids.append(mid)
        if len(self.mids) > self.hist_len:
            self.mids = self.mids[-self.hist_len:]

        equity = cash + pos * mid
        if self.start_equity is None:
            self.start_equity = equity
            self.peak_equity = equity
        self.peak_equity = max(self.peak_equity, equity)

        # sync campaign state with the actual position
        if pos == 0 and self.side != 0:
            self._reset_campaign()
        elif pos != 0 and self.side != int(np.sign(pos)):
            self.side = int(np.sign(pos))
            self.last_add_price = mid
            self.extreme = mid
            self.entry_step = step

        n = len(self.mids)
        if n < self.breakout_lb + 2:
            return []

        arr = np.asarray(self.mids, dtype=float)
        diffs = np.diff(arr[-(self.vol_lb + 1):])
        vol = float(np.std(diffs)) if len(diffs) > 2 else 0.0
        vol = max(vol, self.tick)

        # ---- read the tape ----
        tp = obs.get("trade_prices", []) or []
        tv = obs.get("trade_volumes", []) or []
        m = min(len(tp), len(tv))
        net_flow = 0.0
        gross_flow = 0.0
        if m > 0:
            v = np.asarray(tv[-m:], dtype=float)[-self.tape_lb:]
            net_flow = float(np.sum(v))
            gross_flow = float(np.sum(np.abs(v)))
        tape_ratio = net_flow / gross_flow if gross_flow > 0 else 0.0

        # book lean: what is the specialist hiding?
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []
        bq = sum(float(q) for _, q in bids[:3]) if bids else 0.0
        aq = sum(float(q) for _, q in asks[:3]) if asks else 0.0
        book_lean = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        prior = arr[-(self.breakout_lb + 1):-1]
        hi = float(np.max(prior))
        lo = float(np.min(prior))
        fast_ma = float(np.mean(arr[-5:]))
        slow_ma = float(np.mean(arr[-self.breakout_lb:]))

        # ---- margin call: equity took a beating, sell everything ----
        dd = self.peak_equity - equity
        margin_limit = max(60.0 * vol * self.max_pos / 10.0, 0.02 * abs(self.start_equity) + 1.0)
        if pos != 0 and dd > margin_limit:
            self._reset_campaign()
            self.peak_equity = equity
            self.cooldown_until = step + 50
            return self._flatten(pos)

        orders = []

        # ---- managing an open campaign ----
        if self.side != 0 and pos != 0:
            if self.side > 0:
                self.extreme = max(self.extreme, mid)
                retrace = self.extreme - mid
            else:
                self.extreme = min(self.extreme, mid)
                retrace = mid - self.extreme

            # trailing stop: tighter when the campaign is large
            stop_k = 4.0 if abs(pos) <= 30 else 3.0
            stopped = retrace > stop_k * vol

            # tape turns against him: heavy prints the wrong way, short trend rolling
            tape_against = (self.side * tape_ratio < -0.45) and (self.side * (fast_ma - slow_ma) < 0)

            # stock "stops acting right": time stop with no progress
            stale = (step - self.entry_step > 120) and (self.side * (mid - self.last_add_price) < 1.0 * vol)

            if stopped or tape_against:
                self._reset_campaign()
                if stopped:
                    self.cooldown_until = step + 10
                return self._flatten(pos)

            if stale:
                # lighten up, keep a little for luck
                cut = abs(pos) // 2
                if cut > 0:
                    side = "sell" if pos > 0 else "buy"
                    self.entry_step = step
                    return self._chunk(side, cut)

            # pyramid: the stock is advancing on good buying, add on paper profits
            cap = self.max_pos if self.side > 0 else self.short_cap
            advanced = self.side * (mid - self.last_add_price) > 2.0 * vol
            tape_ok = self.side * tape_ratio > 0.15
            if advanced and tape_ok and abs(pos) < cap:
                add = min(self.pyramid_lot, cap - abs(pos))
                if add > 0:
                    side = "buy" if self.side > 0 else "sell"
                    orders += self._chunk(side, add)
                    self.last_add_price = mid
            return orders

        # ---- flat: wait for the tape to show its hand ----
        if step < self.cooldown_until:
            return []

        spread = obs.get("spread", None)
        if spread is not None and np.isfinite(spread) and spread > 8.0 * vol:
            return []  # a thin board is no place to buy at the market

        long_signal = (
            mid > hi
            and tape_ratio > 0.30
            and fast_ma > slow_ma
            and book_lean > -0.5
        )
        short_signal = (
            mid < lo
            and tape_ratio < -0.40
            and fast_ma < slow_ma
            and book_lean < 0.5
        )

        if long_signal:
            size = self.entry_lot + (10 if tape_ratio > 0.6 else 0)
            size = min(size, self.max_pos)
            orders += self._chunk("buy", size)
            self.side = 1
            self.last_add_price = mid
            self.extreme = mid
            self.entry_step = step
        elif short_signal:
            size = min(self.entry_lot, self.short_cap)
            orders += self._chunk("sell", size)
            self.side = -1
            self.last_add_price = mid
            self.extreme = mid
            self.entry_step = step

        return orders
