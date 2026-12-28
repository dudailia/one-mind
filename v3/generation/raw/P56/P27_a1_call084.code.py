import math
import numpy as np


class Strategy:
    """
    I'm not selling, I'm holding the line.

    - Watch the tape for a squeeze: a sharp up-move, ideally with buyers lifting offers.
    - When it goes, ape in with market orders until the position is maxed out.
    - Red candle after I'm in? That's a discount. Buy more.
    - There is no sell order anywhere in this code. Selling is surrender.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.keep = 300
        self.fast = 8            # the candle everyone is screenshotting
        self.slow = 30           # the bigger run
        self.warmup = 12

        self.believer = False    # flips once, never flips back
        self.peak = None         # highest price seen since I got in

    # ---------- reading the hype ----------

    def _move_score(self, lookback):
        """Size of the recent move relative to normal noise, and in price."""
        if len(self.mids) <= lookback:
            return 0.0, 0.0
        arr = np.array(self.mids[-120:], dtype=float)
        vol = float(np.std(np.diff(arr))) if len(arr) > 2 else 0.0
        vol = max(vol, 0.5 * self.tick)
        move = self.mids[-1] - self.mids[-1 - lookback]
        return move / (vol * math.sqrt(lookback)), move

    def _buy_pressure(self, obs):
        """Signed volume share on the recent tape: +1 is all buyers."""
        vols = list(obs.get("trade_volumes") or [])[-20:]
        total = sum(abs(v) for v in vols)
        if total <= 0:
            return 0.0
        return float(sum(vols)) / float(total)

    def _squeeze_on(self, obs, step):
        if len(self.mids) < self.warmup:
            return False
        z_fast, m_fast = self._move_score(self.fast)
        z_slow, m_slow = self._move_score(self.slow)
        pressure = self._buy_pressure(obs)

        # FOMO: the longer I sit in cash, the less proof I need.
        bar = max(0.7, 1.5 - 0.002 * step)

        # Retail piling in together lowers the bar too.
        if pressure > 0.3:
            bar *= 0.75

        min_move = 2.0 * self.tick
        fast_rip = z_fast > bar and m_fast >= min_move
        slow_rip = z_slow > bar and m_slow >= min_move and m_fast > 0
        return fast_rip or slow_rip

    # ---------- orders ----------

    def _market_buys(self, room, clips):
        orders = []
        clips = min(clips, self.max_orders)
        while room > 0 and len(orders) < clips:
            q = min(room, self.max_qty)
            orders.append({"side": "buy", "type": "market", "qty": int(q)})
            room -= q
        return orders

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        if mid is None or not math.isfinite(mid):
            return []
        mid = float(mid)
        step = int(obs.get("step", 0))
        position = int(obs.get("position", 0))

        self.mids.append(mid)
        if len(self.mids) > self.keep:
            self.mids = self.mids[-self.keep:]

        squeeze = self._squeeze_on(obs, step)
        if squeeze and not self.believer:
            self.believer = True
            self.peak = mid

        if not self.believer:
            return []

        self.peak = mid if self.peak is None else max(self.peak, mid)

        room = self.max_pos - position
        if room <= 0:
            # Fully loaded. Nothing to do but hold the line.
            return []

        # It's ripping: slam the ask, half the account per step.
        if squeeze:
            return self._market_buys(room, 5)

        # It's dipping: they're trying to shake us out. Buy the dip.
        if mid <= self.peak - 3.0 * self.tick:
            return self._market_buys(room, 3)

        # Going sideways: keep adding until I'm all in.
        return self._market_buys(room, 1)
