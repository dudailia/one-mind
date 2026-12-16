import math
import numpy as np


class Strategy:
    """
    Phone-between-shifts momentum chaser.
    "If it's on the leaderboard by ten, I'm already in it."
    Long-only (2021 Seoul retail doesn't short): spot the surge, jump in,
    size up fast while it runs, dump everything the moment the crowd turns.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.hist_cap = 400

        # leaderboard / surge detection
        self.fast = 10
        self.slow = 40
        self.board_window = 150
        self.flow_window = 20

        # trade state
        self.in_trade = False
        self.entry_step = -1
        self.peak = 0.0
        self.last_high_step = -1
        self.last_add_step = -1
        self.cooldown_until = -1

    # ---------- helpers ----------
    def _vol(self):
        n = len(self.mids)
        if n < 12:
            return max(self.tick, 1e-9)
        arr = np.asarray(self.mids[-60:], dtype=float)
        d = np.diff(arr)
        v = float(np.std(d)) if d.size > 1 else 0.0
        return max(v, self.tick * 0.5, 1e-9)

    def _flow(self, obs):
        vols = obs.get("trade_volumes") or []
        if not vols:
            return 0.0
        v = np.asarray(vols[-self.flow_window:], dtype=float)
        tot = float(np.sum(np.abs(v)))
        if tot <= 0:
            return 0.0
        return float(np.sum(v)) / tot

    def _book_imb(self, obs):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = sum(float(q) for _, q in bids[:3]) if bids else 0.0
        aq = sum(float(q) for _, q in asks[:3]) if asks else 0.0
        if bq + aq <= 0:
            return 0.0
        return (bq - aq) / (bq + aq)

    def _orders(self, side, total):
        out = []
        total = int(total)
        while total > 0 and len(out) < self.max_orders:
            q = min(self.max_qty, total)
            out.append({"side": side, "type": "market", "qty": int(q)})
            total -= q
        return out

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        step = int(obs.get("step", 0))
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))

        if mid is None or not math.isfinite(float(mid)) or float(mid) <= 0:
            return []
        mid = float(mid)
        self.mids.append(mid)
        if len(self.mids) > self.hist_cap:
            self.mids = self.mids[-self.hist_cap:]

        # stray short (shouldn't happen) -> cover it
        if pos < 0:
            return self._orders("buy", -pos)

        n = len(self.mids)
        if n < self.slow + 2:
            return []

        vol = self._vol()
        flow = self._flow(obs)
        imb = self._book_imb(obs)

        fast_ret = mid - self.mids[-1 - self.fast]
        slow_ret = mid - self.mids[-1 - self.slow]
        fast_z = fast_ret / (vol * math.sqrt(self.fast))
        slow_z = slow_ret / (vol * math.sqrt(self.slow))

        window = self.mids[-self.board_window:]
        lo = min(window)
        hi = max(window)
        rng = max(hi - lo, vol)
        # "top-gainers list": how far it's run off the recent low, and near the highs
        gain_z = (mid - lo) / (vol * math.sqrt(len(window)))
        near_high = (mid - lo) / rng

        spread = float(ba - bb) if (bb is not None and ba is not None) else self.tick
        if not math.isfinite(spread) or spread < 0:
            spread = self.tick
        spread_ok = spread <= max(6 * self.tick, 3.0 * vol)

        orders = []

        # ---------- in a position: ride it or bail ----------
        if pos > 0 and self.in_trade:
            if mid > self.peak:
                self.peak = mid
                self.last_high_step = step

            trail = max(3.0 * vol * math.sqrt(3), 3 * self.tick)
            drawdown = self.peak - mid

            crowd_turning = (flow < -0.25 and fast_z < -0.3) or (fast_z < -1.2)
            stopped = drawdown > trail
            stale = (step - self.last_high_step) > 40
            too_long = (step - self.entry_step) > 300

            if stopped or crowd_turning or stale or too_long:
                self.in_trade = False
                self.cooldown_until = step + 15
                return self._orders("sell", pos)

            # size up fast while it's running: new highs + buyers still in control
            running = (
                mid >= self.peak - 0.5 * vol
                and fast_z > 0.6
                and flow > 0.15
                and spread_ok
            )
            if running and pos < self.max_pos and step - self.last_add_step >= 2:
                add = min(self.max_pos - pos, 30 if fast_z > 1.5 else 20)
                orders += self._orders("buy", add)
                self.last_add_step = step
            return orders

        if pos > 0 and not self.in_trade:
            # leftover from an exit that didn't fully fill: keep dumping
            return self._orders("sell", pos)

        # ---------- flat: scanning the leaderboard ----------
        if step < self.cooldown_until:
            return []

        on_board = gain_z > 1.2 and near_high > 0.8 and slow_z > 0.8
        surging = fast_z > 0.9 and flow > 0.25 and imb > -0.3

        if on_board and surging and spread_ok:
            self.in_trade = True
            self.entry_step = step
            self.peak = mid
            self.last_high_step = step
            self.last_add_step = step
            first = 40 if (fast_z > 1.8 and flow > 0.5) else 30
            first = min(first, self.max_pos)
            orders += self._orders("buy", first)

        return orders
