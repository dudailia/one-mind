import math
import numpy as np


class Strategy:
    """
    FLSH leaderboard chaser.

    How the trader thinks:
      - The "top gainers list" is the stock's gain since the open, measured
        against how far a normal random drift would have taken it by now.
        If FLSH is unusually far up and sitting near its session high, it is
        "on the board" and everybody is staring at it.
      - Only jump in while it is actively surging: price pushing over the last
        few steps, buyers lifting the offer on the tape.
      - Buy at the offer with a cap two ticks through. Phone traders do not
        sit on the bid.
      - When it keeps printing new highs, keep adding, and add bigger each time.
      - The crowd turning is what ends the trade. That shows up as sellers
        taking over the tape, a slip off the peak, or the run going quiet.
        Dump everything at market.
      - Flat and between shifts: only glance at the app every few steps.
        In a position: glued to the screen every step.
      - Long only. Retail in Seoul does not short the gainers list.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.open_px = None
        self.mids = []
        self.session_high = None

        self.in_trade = False
        self.entry_px = 0.0
        self.peak = 0.0
        self.peak_step = 0
        self.adds = 0
        self.entry_step = 0

        self.cooldown_until = -1
        self.glance_every = 3
        self.losses_in_row = 0

    # ---------- helpers ----------
    def _chunks(self, side, total, otype="market", price=None):
        orders = []
        total = int(total)
        while total > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, total)
            o = {"side": side, "type": otype, "qty": int(q)}
            if otype == "limit":
                o["price"] = round(price, 2)
            orders.append(o)
            total -= q
        return orders

    def _sigma(self):
        m = self.mids[-61:]
        if len(m) < 6:
            return 0.002
        arr = np.asarray(m, dtype=float)
        r = np.diff(np.log(arr))
        s = float(np.std(r))
        if not math.isfinite(s) or s <= 0:
            s = 0.0005
        return max(s, 0.0002)

    @staticmethod
    def _flow(vols, n):
        v = vols[-n:] if vols else []
        if not v:
            return 0.0
        tot = 0.0
        ab = 0.0
        for x in v:
            tot += x
            ab += abs(x)
        return tot / ab if ab > 0 else 0.0

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        step = int(obs.get("step", 0))
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")

        if mid is None or not math.isfinite(mid) or mid <= 0:
            if pos > 0:
                return self._chunks("sell", pos)
            return []

        self.mids.append(float(mid))
        if len(self.mids) > 250:
            self.mids = self.mids[-250:]
        if self.open_px is None:
            self.open_px = float(mid)
            self.session_high = float(mid)
        self.session_high = max(self.session_high, float(mid))

        # Never hold a short. Cover it.
        if pos < 0:
            return self._chunks("buy", -pos)

        sigma = self._sigma()
        vols = list(obs.get("trade_volumes") or [])
        flow_fast = self._flow(vols, 10)
        flow_slow = self._flow(vols, 30)

        n = len(self.mids)
        lb = min(10, n - 1)
        mom = math.log(mid / self.mids[-1 - lb]) if lb > 0 else 0.0
        mom_z = mom / (sigma * math.sqrt(max(lb, 1)))

        gain = math.log(mid / self.open_px)
        elapsed = max(step, 1)
        board_z = gain / (sigma * math.sqrt(elapsed))
        near_high = mid >= self.session_high * (1.0 - 2.0 * sigma)

        # ---- trade bookkeeping from actual fills ----
        if pos > 0 and not self.in_trade:
            self.in_trade = True
            self.entry_px = float(mid)
            self.peak = float(mid)
            self.peak_step = step
            self.adds = 0
            self.entry_step = step
        elif pos == 0 and self.in_trade:
            self.in_trade = False
            if mid < self.entry_px:
                self.losses_in_row += 1
                self.cooldown_until = step + 15 + 5 * min(self.losses_in_row, 4)
            else:
                self.losses_in_row = 0
                self.cooldown_until = step + 6

        # ---- managing a running position ----
        if pos > 0:
            new_high = mid > self.peak
            if new_high:
                self.peak = float(mid)
                self.peak_step = step

            # Trailing room grows a little once the trade is paying.
            up = (self.peak - self.entry_px) / self.entry_px
            trail = max(3.5 * sigma, 4 * self.tick / mid)
            if up > 6 * sigma:
                trail *= 1.3
            off_peak = (self.peak - mid) / self.peak

            crowd_turning = flow_fast < -0.35 and mid < self.peak
            slipped = off_peak > trail
            went_quiet = (step - self.peak_step) > 12
            hard_stop = mid < self.entry_px * (1.0 - 4.0 * sigma)
            stale = (step - self.entry_step) > 60 and up < 2 * sigma

            if crowd_turning or slipped or went_quiet or hard_stop or stale:
                return self._chunks("sell", pos)

            # Pyramid into strength, and bigger each time.
            if (new_high and flow_fast > 0.15 and mom_z > 0.8
                    and pos < self.max_pos and best_ask is not None):
                add = min(10 * (self.adds + 2), self.max_pos - pos)
                if add > 0:
                    self.adds += 1
                    cap = float(best_ask) + 2 * self.tick
                    return self._chunks("buy", add, "limit", cap)
            return []

        # ---- flat: phone check ----
        if step < self.cooldown_until:
            return []
        if step % self.glance_every != 0:
            return []
        if n < 12 or best_ask is None or best_bid is None:
            return []

        spread = float(obs.get("spread", best_ask - best_bid))
        if spread > max(6 * sigma * mid, 5 * self.tick):
            return []  # too thin to chase

        # Earlier in the session it takes less to get noticed:
        # "on the board by ten."
        early = step < 200
        need_board = 0.9 if early else 1.3
        need_mom = 1.1 if early else 1.5
        need_board += 0.25 * min(self.losses_in_row, 3)

        on_board = board_z > need_board and gain > 3 * sigma and near_high
        surging = mom_z > need_mom and flow_fast > 0.25 and flow_slow > 0.05

        if on_board and surging:
            size = 30 if mom_z > 2.5 else 20
            size = min(size, self.max_pos)
            cap = float(best_ask) + 2 * self.tick
            return self._chunks("buy", size, "limit", cap)

        return []
