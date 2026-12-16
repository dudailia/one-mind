import math
import numpy as np


class Strategy:
    """
    The Geneva family-office mandate, translated to one stock.

    "We have been rich for four generations by doing very little."

    Principles:
      1. Cash is the default. Nothing happens unless the market offers a disaster discount.
      2. A discount is measured against the stock's own volatility, never in absolute terms.
      3. We do not catch falling knives. We wait until the knife is on the floor:
         selling must have exhausted itself and new lows must have stopped.
      4. We buy patiently and passively, in small tranches, at the bid, like a private
         bank working an order for an old client. We never use the full allotment.
      5. We take the recovery we were paid for and return to cash. We never short.
      6. If we are wrong, we leave at once, and the family remembers for a long time.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # A conservative ceiling: never deploy more than 60% of the allowed position.
        self.ceiling = max(1, int(0.6 * self.max_pos))

        self.mids = []
        self.hist_cap = 3000
        self.warmup = 250
        self.peak_window = 600
        self.vol_window = 300
        self.horizon = 300          # "months" mapped to steps

        # Cost basis bookkeeping from observed cash and position changes.
        self.prev_pos = 0
        self.prev_cash = None
        self.cost_basis = 0.0       # total cost of the shares currently held
        self.entry_peak = None      # peak that defined the discount when we first bought
        self.entry_step = None

        self.last_tranche_step = -10**9
        self.tranche_spacing = 12   # patience between purchases
        self.cooldown_until = -1    # after a loss, the family sits out
        self.exiting = False
        self.stop_mode = False

    # ------------------------------------------------------------------ helpers
    def _update_book(self, pos, cash):
        if self.prev_cash is None:
            self.prev_cash = cash
            self.prev_pos = pos
            return
        dpos = pos - self.prev_pos
        dcash = cash - self.prev_cash
        if dpos != 0:
            if self.prev_pos >= 0 and pos >= 0:
                if dpos > 0:
                    self.cost_basis += -dcash
                else:
                    if self.prev_pos > 0:
                        frac = (-dpos) / float(self.prev_pos)
                        self.cost_basis *= max(0.0, 1.0 - frac)
            else:
                self.cost_basis = 0.0
        if pos <= 0:
            self.cost_basis = 0.0
        self.prev_pos = pos
        self.prev_cash = cash

    def _sigma_horizon(self):
        n = min(len(self.mids), self.vol_window + 1)
        if n < 30:
            return None
        arr = np.asarray(self.mids[-n:], dtype=float)
        arr = arr[arr > 0]
        if len(arr) < 30:
            return None
        r = np.diff(np.log(arr))
        s = float(np.std(r))
        if not math.isfinite(s) or s <= 0:
            s = 1e-4
        return s * math.sqrt(self.horizon)

    def _selling_exhausted(self, obs):
        vols = obs.get("trade_volumes") or []
        if len(vols) < 20:
            return False
        v = np.asarray(vols, dtype=float)
        older = v[:-12]
        recent = v[-12:]
        old_sell = -float(np.sum(older[older < 0]))
        old_tot = float(np.sum(np.abs(older))) + 1e-9
        rec_sell = -float(np.sum(recent[recent < 0]))
        rec_tot = float(np.sum(np.abs(recent))) + 1e-9
        # Earlier capitulation (sellers dominant), now sellers have tired.
        heavy_before = old_sell / old_tot > 0.5
        tired_now = rec_sell / rec_tot < 0.55
        return heavy_before and tired_now or (rec_sell / rec_tot < 0.4)

    def _floor_holding(self, mid):
        # No new low over the recent past: the knife is on the floor.
        if len(self.mids) < 40:
            return False
        recent_low = min(self.mids[-40:])
        older_low = min(self.mids[-40:-15])
        last_low = min(self.mids[-15:])
        return last_low >= older_low and mid > recent_low * (1.0 + 0.002)

    def _px(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    # ------------------------------------------------------------------ main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            return []

    def _decide(self, obs):
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")

        self._update_book(pos, cash)

        if not math.isfinite(mid) or mid <= 0:
            return []
        self.mids.append(mid)
        if len(self.mids) > self.hist_cap:
            self.mids = self.mids[-self.hist_cap:]

        bid = float(bid) if bid is not None and math.isfinite(float(bid)) and float(bid) > 0 else mid - self.tick
        ask = float(ask) if ask is not None and math.isfinite(float(ask)) and float(ask) > 0 else mid + self.tick

        orders = []

        # We never hold a short. If one appears, close it quietly.
        if pos < 0:
            q = min(self.max_qty, -pos)
            orders.append({"side": "buy", "type": "limit", "price": self._px(ask), "qty": q})
            return orders

        if len(self.mids) < self.warmup:
            return []

        sig_h = self._sigma_horizon()
        if sig_h is None:
            return []

        window = self.mids[-self.peak_window:]
        peak = max(window)
        dd = 1.0 - mid / peak if peak > 0 else 0.0
        severe = max(0.07, 2.2 * sig_h)

        # ---------------------------------------------------------- holding
        if pos > 0:
            avg = self.cost_basis / pos if self.cost_basis > 0 else mid
            gain = mid / avg - 1.0
            stop = max(0.05, 1.3 * sig_h)
            held = step - (self.entry_step if self.entry_step is not None else step)
            ref_peak = self.entry_peak if self.entry_peak else peak
            recovered = mid >= avg + 0.5 * (ref_peak - avg)

            # Disaster avoidance: we were wrong, leave immediately.
            if gain <= -stop or self.stop_mode:
                self.stop_mode = True
                self.cooldown_until = step + 1500
                remaining = pos
                n = 0
                while remaining > 0 and n < min(3, self.max_orders):
                    q = min(self.max_qty, remaining)
                    orders.append({"side": "sell", "type": "market", "qty": q})
                    remaining -= q
                    n += 1
                return orders

            # Take the recovery we were paid for.
            take = gain >= max(0.6 * sig_h, 0.03) or recovered
            # Patience has limits: after a long hold, a modest gain is enough.
            stale = held > 3 * self.horizon and gain > 0.005
            if take or stale or self.exiting:
                self.exiting = True
                q = min(self.max_qty, pos)
                spread = ask - bid
                px = ask if spread > self.tick else ask
                orders.append({"side": "sell", "type": "limit", "price": self._px(px), "qty": q})
                if pos > q and gain > 0.0:
                    q2 = min(self.max_qty, pos - q)
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._px(ask + self.tick), "qty": q2})
                return orders

        # Back in cash: reset state.
        if pos == 0:
            if self.exiting or self.stop_mode:
                self.entry_peak = None
                self.entry_step = None
            self.exiting = False
            self.stop_mode = False

        # ---------------------------------------------------------- buying
        if step < self.cooldown_until:
            return orders
        if dd < severe:
            return orders
        if not (self._selling_exhausted(obs) and self._floor_holding(mid)):
            return orders
        if step - self.last_tranche_step < self.tranche_spacing:
            return orders

        # Deeper discounts earn a larger, but still modest, commitment.
        depth = dd / severe
        if depth >= 2.0:
            allowed = self.ceiling
        elif depth >= 1.5:
            allowed = int(self.ceiling * 2 / 3)
        else:
            allowed = int(self.ceiling / 3)
        allowed = max(0, min(allowed, self.max_pos))
        room = allowed - pos
        if room <= 0:
            return orders

        q = min(self.max_qty, room, max(1, self.max_qty // 2) if depth < 1.5 else self.max_qty)
        spread = ask - bid
        # Work the order at the bid; improve by one tick only if the spread is generous.
        px = bid + self.tick if spread > 2 * self.tick else bid
        orders.append({"side": "buy", "type": "limit", "price": self._px(px), "qty": int(q)})
        self.last_tranche_step = step
        if self.entry_peak is None:
            self.entry_peak = peak
            self.entry_step = step
        return orders
