import math
import numpy as np


class Strategy:
    """
    The Weekend Punter, 2003.
    "One good drill hole and I'm retired."

    Long only. Wait for a quiet little stock to suddenly wake up: price pokes
    above its recent range on a burst of buying. When it does, back up the
    truck with market orders. No limit-order finesse; you don't miss the
    rocket over a cent. Then let it ride with a loose trailing stop. If the
    "assay results" never come and the stock just sits there, dump it and
    wait for the next whisper. Twenty duds are fine if one goes to the moon.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.hist_cap = 400

        # Punter settings
        self.breakout_lookback = 25      # range to break out of
        self.vol_window = 8              # recent trades for "volume spike"
        self.spike_mult = 1.6            # recent size vs normal size
        self.min_buy_ratio = 0.55        # share of recent volume buyer-initiated

        self.entry_price = None
        self.peak = None
        self.entry_step = None
        self.cooldown_until = -1

        self.hard_stop = 0.08            # bail if it falls 8% under entry
        self.trail_loose = 0.10          # 10% off the peak early on
        self.trail_tight = 0.06          # tighter once it's a real winner
        self.big_win = 0.25              # +25% counts as "a real winner"
        self.dud_steps = 60              # no move by now means it's a dry hole
        self.dud_gain = 0.02

    # ------------------------------------------------------------------ utils
    @staticmethod
    def _ok(x):
        try:
            return x is not None and math.isfinite(float(x)) and float(x) > 0
        except Exception:
            return False

    def _market(self, side, qty):
        orders = []
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            qty -= q
        return orders

    def _reset_trade(self):
        self.entry_price = None
        self.peak = None
        self.entry_step = None

    # ------------------------------------------------------------- the whisper
    def _hot_tip(self, obs, mid):
        if len(self.mids) < self.breakout_lookback + 2:
            return False

        prior = self.mids[-(self.breakout_lookback + 1):-1]
        prior_high = max(prior)
        prior_low = min(prior)
        if not (mid > prior_high + 0.5 * self.tick):
            return False

        # Want a stock that was asleep, not one already up 50%.
        if prior_low > 0 and (prior_high - prior_low) / prior_low > 0.15:
            return False

        vols = obs.get("trade_volumes") or []
        if len(vols) < self.vol_window + 5:
            return False
        v = np.asarray(vols[-50:], dtype=float)
        v = v[np.isfinite(v)]
        if v.size < self.vol_window + 5:
            return False

        recent = v[-self.vol_window:]
        older = v[:-self.vol_window]
        recent_abs = np.abs(recent)
        older_avg = float(np.mean(np.abs(older))) if older.size else 0.0
        recent_avg = float(np.mean(recent_abs))
        total = float(np.sum(recent_abs))
        if total <= 0:
            return False
        buy_ratio = float(np.sum(recent[recent > 0])) / total

        spike = older_avg > 0 and recent_avg >= self.spike_mult * older_avg
        # Or plenty of trades all hitting the ask at once
        stampede = buy_ratio >= 0.8 and recent_avg >= older_avg

        return (spike or stampede) and buy_ratio >= self.min_buy_ratio

    # -------------------------------------------------------------- main loop
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))

        mid = obs.get("mid")
        if not self._ok(mid):
            bb, ba = obs.get("best_bid"), obs.get("best_ask")
            if self._ok(bb) and self._ok(ba):
                mid = 0.5 * (float(bb) + float(ba))
            elif self._ok(bb):
                mid = float(bb)
            elif self._ok(ba):
                mid = float(ba)
            else:
                return []
        mid = float(mid)

        self.mids.append(mid)
        if len(self.mids) > self.hist_cap:
            self.mids = self.mids[-self.hist_cap:]

        orders = []

        # A punter never shorts; if we're somehow short, cover it.
        if pos < 0:
            self._reset_trade()
            return self._market("buy", -pos)

        # ----------------------------------------------------- holding a ticket
        if pos > 0:
            if self.entry_price is None:
                self.entry_price = mid
                self.peak = mid
                self.entry_step = step
            self.peak = max(self.peak, mid)

            gain_from_entry = (mid - self.entry_price) / self.entry_price
            peak_gain = (self.peak - self.entry_price) / self.entry_price
            drawdown = (self.peak - mid) / self.peak if self.peak > 0 else 0.0

            trail = self.trail_tight if peak_gain >= self.big_win else self.trail_loose

            bust = gain_from_entry <= -self.hard_stop
            trailed_out = peak_gain > 0.03 and drawdown >= trail
            dry_hole = (step - self.entry_step) >= self.dud_steps and peak_gain < self.dud_gain

            if bust or trailed_out or dry_hole:
                orders = self._market("sell", pos)
                self._reset_trade()
                self.cooldown_until = step + 10
                return orders

            # Still loading up if the first buy didn't fully fill and it's running.
            if pos < self.max_pos and gain_from_entry > 0 and drawdown < 0.03:
                orders = self._market("buy", self.max_pos - pos)
            return orders

        # ------------------------------------------------------------- flat
        self._reset_trade()
        if step < self.cooldown_until:
            return []

        if self._hot_tip(obs, mid):
            # Lottery ticket: all in, at market.
            self.entry_price = mid
            self.peak = mid
            self.entry_step = step
            return self._market("buy", self.max_pos)

        return []
