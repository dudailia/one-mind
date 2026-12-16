import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.hist_cap = 400
        self.session_open = None

        # momentum-chaser state
        self.in_trade = False
        self.entry_step = 0
        self.entry_price = 0.0
        self.peak = 0.0
        self.last_add_step = -999
        self.cooldown_until = -1
        self.adds = 0

        # knobs
        self.fast = 10          # "is it surging right now" window
        self.slow = 40          # "is it on the leaderboard" window
        self.vol_win = 60
        self.max_hold = 150     # minutes-horizon: don't marry it
        self.cooldown = 15

    # ---------- helpers ----------
    def _vol(self):
        n = len(self.mids)
        if n < 6:
            return None
        w = np.asarray(self.mids[-min(n, self.vol_win):], dtype=float)
        d = np.diff(w)
        s = float(np.std(d)) if d.size > 1 else 0.0
        return max(s, self.tick * 0.5)

    def _flow(self, vols, k=30):
        if not vols:
            return 0.0
        v = np.asarray(vols[-k:], dtype=float)
        tot = float(np.sum(np.abs(v)))
        if tot <= 0:
            return 0.0
        return float(np.sum(v)) / tot

    def _book_tilt(self, bids, asks):
        bq = sum(q for _, q in bids[:5]) if bids else 0
        aq = sum(q for _, q in asks[:5]) if asks else 0
        if bq + aq <= 0:
            return 0.0
        return (bq - aq) / float(bq + aq)

    def _market(self, side, qty):
        orders = []
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": q})
            qty -= q
        return orders

    def _dump(self, pos):
        # get out before the crowd turns
        self.in_trade = False
        self.adds = 0
        if pos > 0:
            return self._market("sell", pos)
        if pos < 0:
            return self._market("buy", -pos)
        return []

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        mid = obs.get("mid", None)
        bid = obs.get("best_bid", None)
        ask = obs.get("best_ask", None)

        try:
            mid = float(mid)
        except (TypeError, ValueError):
            return []
        if not math.isfinite(mid) or mid <= 0:
            return []

        self.mids.append(mid)
        if len(self.mids) > self.hist_cap:
            self.mids = self.mids[-self.hist_cap:]
        if self.session_open is None:
            self.session_open = mid

        # Retail Seoul in 2021: no shorting the hot name. Clean up any stray short.
        if pos < 0:
            return self._market("buy", -pos)

        vol = self._vol()
        if vol is None or len(self.mids) < self.fast + 1:
            return []

        trade_vols = list(obs.get("trade_volumes", []) or [])
        flow = self._flow(trade_vols, 30)
        flow_fast = self._flow(trade_vols, 10)
        tilt = self._book_tilt(obs.get("bids", []) or [], obs.get("asks", []) or [])

        fast_mom = (mid - self.mids[-1 - self.fast]) / vol
        slow_n = min(self.slow, len(self.mids) - 1)
        slow_mom = (mid - self.mids[-1 - slow_n]) / vol
        # "top gainers": up on the day and near the high of the recent window
        window = self.mids[-min(len(self.mids), 120):]
        hi = max(window)
        lo = min(window)
        rng = max(hi - lo, vol)
        near_high = (mid - lo) / rng  # 1.0 = at the high
        day_gain = (mid - self.session_open) / vol

        spread = float(obs.get("spread", 0.0) or 0.0)
        spread_ok = spread <= max(6 * self.tick, 3.0 * vol)

        # ---------------- in a position: ride it or bail ----------------
        if pos > 0:
            if not self.in_trade:
                # adopt position we somehow hold
                self.in_trade = True
                self.entry_price = mid
                self.entry_step = step
                self.peak = mid
            self.peak = max(self.peak, mid)

            trail = max(4.0 * vol, 3 * self.tick)
            hard_stop = max(6.0 * vol, 4 * self.tick)
            held = step - self.entry_step

            crowd_turning = flow_fast < -0.35 and fast_mom < 0
            stalled = held > 25 and fast_mom < -0.5 and flow < 0
            if (mid <= self.peak - trail
                    or mid <= self.entry_price - hard_stop
                    or crowd_turning
                    or stalled
                    or held >= self.max_hold):
                self.cooldown_until = step + self.cooldown
                return self._dump(pos)

            # take some off into a vertical spike — sell into the FOMO
            if fast_mom > 8 and flow_fast > 0.6 and pos >= 40:
                return self._market("sell", min(20, pos))

            # size up fast while it keeps running and we're green
            running = (fast_mom > 1.5 and flow > 0.15 and near_high > 0.8
                       and mid > self.entry_price)
            if (running and pos < self.max_pos and step - self.last_add_step >= 2
                    and spread_ok):
                add = min(10 + 10 * self.adds, 30, self.max_pos - pos)
                self.adds += 1
                self.last_add_step = step
                return self._market("buy", add)
            return []

        # ---------------- flat: look for the leaderboard runner ----------------
        self.in_trade = False
        if step < self.cooldown_until:
            return []
        if not spread_ok:
            return []

        on_board = slow_mom > 3.0 and day_gain > 1.0 and near_high > 0.85
        surging = fast_mom > 2.0 and flow > 0.25 and flow_fast > 0.2
        book_ok = tilt > -0.4

        if on_board and surging and book_ok:
            # jump in with size; conviction scales with strength of the surge
            strength = min(fast_mom / 2.0, 3.0)
            qty = int(min(self.max_pos, 20 + 10 * round(strength)))
            self.in_trade = True
            self.entry_step = step
            self.entry_price = float(ask) if ask is not None and math.isfinite(float(ask)) else mid
            self.peak = mid
            self.adds = 0
            self.last_add_step = step
            return self._market("buy", qty)

        return []
