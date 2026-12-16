import math
import numpy as np


class Strategy:
    """
    2003 weekend punter on the Sydney boards, chasing speculative mining
    penny stocks through a discount broker.

    "One good drill hole and I'm retired."

    The punter's rules:
      - Wait for the stock to wake up: price pokes above its recent range
        while the tape lights up with buying (the "whisper" of a discovery).
      - Jump in hard with market orders. No haggling over a tick or two.
      - Let it ride. No profit targets; only bail if it collapses well off
        the high, or if the "drill results" never come and it just sits there.
      - Lose small and often, wait for the one rocket.
      - Never short. Punters buy tickets, they don't sell them.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.hist_cap = 400

        # Breakout detection
        self.lookback = 30          # range the price has to break out of
        self.min_hist = 20
        self.vol_short = 8          # recent trades for the "spike"
        self.spike_mult = 1.6       # recent per-trade volume vs typical
        self.flow_min = 0.25        # net buy share of recent volume

        # Sizing: reckless; nearly the whole stake on each ticket
        self.punt_size = self.max_pos

        # Riding the winner
        self.trail_frac = 0.12      # bail if it gives back this much from the peak
        self.trail_ticks = 25       # but never tighter than this many ticks
        self.stale_steps = 120      # no new high for this long: the hole was a dud
        self.cooldown_steps = 15    # brief licking of wounds after an exit

        # Rare blind punt on a whisper from the pub
        self.whisper_prob = 0.002

        # State
        self.in_trade = False
        self.entry_price = 0.0
        self.peak = 0.0
        self.last_high_step = 0
        self.cooldown_until = -1

    # ---------- helpers ----------
    def _valid(self, x):
        try:
            return x is not None and math.isfinite(float(x)) and float(x) > 0
        except Exception:
            return False

    def _buy_orders(self, qty):
        orders = []
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, qty)
            orders.append({"side": "buy", "type": "market", "qty": int(q)})
            qty -= q
        return orders

    def _sell_orders(self, qty):
        orders = []
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, qty)
            orders.append({"side": "sell", "type": "market", "qty": int(q)})
            qty -= q
        return orders

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        mid = obs.get("mid")
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")

        if not self._valid(mid):
            if self._valid(best_bid) and self._valid(best_ask):
                mid = 0.5 * (float(best_bid) + float(best_ask))
            else:
                return []
        mid = float(mid)

        self.mids.append(mid)
        if len(self.mids) > self.hist_cap:
            self.mids = self.mids[-self.hist_cap:]

        # Never hold a short. If one appears somehow, cover it.
        if pos < 0:
            return self._buy_orders(-pos)

        # Sync state with reality
        if pos == 0 and self.in_trade:
            self.in_trade = False
            self.cooldown_until = step + self.cooldown_steps
        if pos > 0 and not self.in_trade:
            self.in_trade = True
            self.entry_price = mid
            self.peak = mid
            self.last_high_step = step

        # ---------- Riding the ticket ----------
        if self.in_trade:
            if mid > self.peak:
                self.peak = mid
                self.last_high_step = step

            trail = max(self.peak * self.trail_frac, self.trail_ticks * self.tick)
            stop = self.peak - trail

            # Collapse off the high: the market didn't believe the assays
            if mid <= stop:
                self.in_trade = False
                self.cooldown_until = step + self.cooldown_steps
                return self._sell_orders(pos)

            # Dud hole: nothing happening for ages, dump and find the next one
            if step - self.last_high_step > self.stale_steps:
                self.in_trade = False
                self.cooldown_until = step + self.cooldown_steps
                return self._sell_orders(pos)

            # Still running and fresh highs on volume: top up to the max
            if pos < self.max_pos and self.last_high_step == step and self._spike(obs):
                return self._buy_orders(self.max_pos - pos)

            return []

        # ---------- Looking for the next rocket ----------
        if step < self.cooldown_until:
            return []
        if len(self.mids) < self.min_hist:
            return []

        prior = self.mids[-(self.lookback + 1):-1]
        if len(prior) < self.min_hist - 1:
            return []
        range_high = max(prior)

        breakout = mid > range_high + 0.5 * self.tick
        if breakout and self._spike(obs):
            self._open(step, mid)
            return self._buy_orders(self.punt_size)

        # The occasional blind punt on a tip from a mate
        if np.random.random() < self.whisper_prob:
            self._open(step, mid)
            return self._buy_orders(self.punt_size // 2)

        return []

    def _open(self, step, mid):
        self.in_trade = True
        self.entry_price = mid
        self.peak = mid
        self.last_high_step = step

    def _spike(self, obs):
        vols = obs.get("trade_volumes") or []
        if len(vols) < self.vol_short + 4:
            return False
        v = np.asarray(vols, dtype=float)
        if not np.all(np.isfinite(v)):
            v = v[np.isfinite(v)]
            if len(v) < self.vol_short + 4:
                return False
        recent = v[-self.vol_short:]
        older = v[:-self.vol_short]
        typical = np.mean(np.abs(older)) if len(older) > 0 else 0.0
        recent_abs = np.mean(np.abs(recent))
        if typical <= 0:
            return False
        tot = np.sum(np.abs(recent))
        if tot <= 0:
            return False
        flow = np.sum(recent) / tot
        return recent_abs >= self.spike_mult * typical and flow >= self.flow_min
