import math
import numpy as np


class Strategy:
    """
    Four generations of wealth, built by doing very little.

    We sit in cash almost all the time. We act only after a severe
    drawdown, once the price is clearly cheap against its own history
    and the selling has visibly exhausted itself. Then we buy modestly,
    patiently, with passive bids. We never short, never borrow, and we
    walk away the moment the thesis is broken. Capital first, return second.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # The family never commits more than a modest fraction of the allowed book.
        self.cap = max(1, min(self.max_pos, int(round(self.max_pos * 0.4))))
        self.tranche = max(1, min(self.max_qty, 10))

        # Long memory: we judge cheapness against months, not minutes.
        self.hist_len = 1500
        self.mids = []
        self.warmup = 150
        self.long_win = 400
        self.vol_win = 200

        # Entry discipline
        self.min_drawdown = 0.12      # at least 12% below the long-run peak
        self.min_dd_sigmas = 3.0      # and a drawdown that is large relative to normal volatility
        self.z_entry = -2.0           # clearly below the long average
        self.calm_window = 15         # selling must have paused: no fresh low in this window

        # Exit discipline
        self.stop_sigmas = 2.5        # thesis broken: cut without argument
        self.stop_floor = 0.05        # but never tolerate more than ~5% loss on cost basis
        self.take_sigmas = 3.0        # a decent recovery is enough; we are not greedy
        self.max_hold = 1200          # do not marry a position

        # State
        self.avg_cost = 0.0
        self.last_pos = 0
        self.entry_step = None
        self.cooldown_until = -1
        self.cooldown_len = 300
        self.last_mid = None

    # ------------------------------------------------------------------ helpers
    def _round_down(self, p):
        return math.floor(p / self.tick + 1e-9) * self.tick

    def _round_up(self, p):
        return math.ceil(p / self.tick - 1e-9) * self.tick

    def _update_cost(self, pos, ref_price):
        delta = pos - self.last_pos
        if pos <= 0:
            self.avg_cost = 0.0
        elif delta > 0:
            prev = max(self.last_pos, 0)
            self.avg_cost = (self.avg_cost * prev + ref_price * delta) / float(prev + delta)
        self.last_pos = pos

    # ------------------------------------------------------------------ main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            return []

    def _decide(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        mid = obs.get("mid")
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")

        if mid is None or not np.isfinite(mid) or mid <= 0:
            if self.last_mid is None:
                return []
            mid = self.last_mid
        self.last_mid = mid

        trades = obs.get("trade_prices") or []
        ref = float(trades[-1]) if len(trades) > 0 else float(mid)
        self._update_cost(pos, ref)
        if pos > 0 and self.entry_step is None:
            self.entry_step = step
        if pos <= 0:
            self.entry_step = None

        self.mids.append(float(mid))
        if len(self.mids) > self.hist_len:
            self.mids = self.mids[-self.hist_len:]

        orders = []

        # We do not hold short positions. If one appears, retire it quietly.
        if pos < 0:
            q = min(-pos, self.max_qty)
            return [{"side": "buy", "type": "market", "qty": int(q)}]

        n = len(self.mids)
        if n < self.warmup:
            return []

        arr = np.asarray(self.mids, dtype=float)
        lw = min(self.long_win, n)
        long_slice = arr[-lw:]
        long_ma = float(np.mean(long_slice))
        long_sd = float(np.std(long_slice))
        peak = float(np.max(arr))

        vw = min(self.vol_win, n - 1)
        rets = np.diff(np.log(arr[-(vw + 1):]))
        sig = float(np.std(rets)) if len(rets) > 1 else 0.0
        if not np.isfinite(sig) or sig <= 0:
            sig = 1e-4

        # A volatility-sized yardstick for meaningful moves over a horizon.
        horizon_sig = sig * math.sqrt(min(lw, 400))

        have_book = (best_bid is not None and best_ask is not None
                     and np.isfinite(best_bid) and np.isfinite(best_ask)
                     and best_ask > best_bid > 0)

        # ---------------------------------------------------------- holding
        if pos > 0:
            cost = self.avg_cost if self.avg_cost > 0 else mid
            pnl_ret = math.log(mid / cost)

            stop_level = -min(self.stop_floor, max(0.02, self.stop_sigmas * horizon_sig * 0.5))
            if pnl_ret <= stop_level:
                # Preservation over pride: exit at once.
                remaining = pos
                while remaining > 0 and len(orders) < self.max_orders:
                    q = min(remaining, self.max_qty)
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                    remaining -= q
                self.cooldown_until = step + self.cooldown_len
                return orders

            held = step - self.entry_step if self.entry_step is not None else 0
            take_level = max(0.03, self.take_sigmas * horizon_sig * 0.5)
            recovered = mid >= long_ma or pnl_ret >= take_level
            stale = held >= self.max_hold and pnl_ret >= 0.0

            if recovered or stale:
                # Sell patiently at the offer side; we are in no hurry when winning.
                q = min(pos, self.max_qty)
                if have_book:
                    px = self._round_up(max(best_ask - self.tick, best_bid + self.tick, mid))
                    orders.append({"side": "sell", "type": "limit", "price": round(px, 2), "qty": int(q)})
                else:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                return orders

            if held >= self.max_hold * 1.5:
                # Far too long; release the capital, gently.
                q = min(pos, self.max_qty)
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                return orders

        # ---------------------------------------------------------- entry
        if step < self.cooldown_until:
            return orders

        drawdown = 1.0 - mid / peak if peak > 0 else 0.0
        z = (mid - long_ma) / long_sd if long_sd > 0 else 0.0
        dd_sigmas = (-math.log(mid / peak)) / horizon_sig if horizon_sig > 0 else 0.0

        severe = (drawdown >= self.min_drawdown and dd_sigmas >= self.min_dd_sigmas
                  and z <= self.z_entry)
        if not severe:
            return orders

        # The selling must have paused: no new low in the recent window,
        # and the price holding at least slightly off that low.
        cw = min(self.calm_window, n - 1)
        recent = arr[-cw:]
        prior_low = float(np.min(arr[-(cw * 3):-cw])) if n > cw * 3 else float(np.min(arr[:-cw]))
        recent_low = float(np.min(recent))
        if recent_low < prior_low * 0.999:
            return orders  # still falling; we do not catch knives
        if mid < recent_low * (1.0 + 0.25 * sig):
            return orders

        # Order flow should not be one-sided selling.
        vols = obs.get("trade_volumes") or []
        if len(vols) >= 10:
            flow = float(np.sum(vols[-20:]))
            tot = float(np.sum(np.abs(vols[-20:]))) + 1e-9
            if flow / tot < -0.4:
                return orders

        # Size: deeper drawdowns earn a larger (still modest) allocation.
        depth = min(1.0, (drawdown - self.min_drawdown) / max(self.min_drawdown, 1e-6) + 0.34)
        target = int(round(self.cap * depth))
        target = max(self.tranche if self.tranche <= self.cap else self.cap, target)
        target = min(target, self.cap)

        if pos >= target:
            return orders

        q = min(target - pos, self.tranche, self.max_qty)
        if q <= 0:
            return orders

        if have_book:
            # Passive bid: we are the patient buyer, never the one paying up.
            px = self._round_down(min(best_bid, mid - self.tick))
            if px <= 0:
                return orders
            orders.append({"side": "buy", "type": "limit", "price": round(px, 2), "qty": int(q)})

        return orders[: self.max_orders]
