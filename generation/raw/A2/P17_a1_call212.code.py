import math
import numpy as np


class Strategy:
    """
    Houston merchant desk, 2008. Physical-and-paper crude.

    The 'physical' read is the order flow and the resting book: who is
    actually lifting barrels and how full the tanks look on each side.
    The 'paper' read is price making fresh extremes. Commit only when both
    say the same thing, then pyramid as the cargo keeps moving. Leave when
    the price stops printing new highs (or new lows for a short), not when
    an opinion changes. The barrels don't care about your opinion.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Desk parameters
        self.lookback = 60          # range the barrels must break out of
        self.stall_base = 28        # steps allowed without a fresh extreme
        self.stall_extra_cap = 20   # mature trends earn more patience
        self.demand_entry = 0.14    # physical confirmation needed to commit
        self.demand_flip = 0.40     # physical reversal that forces exit
        self.giveback_mult = 1.6    # how far off the extreme we tolerate
        self.add_spacing_mult = 1.1 # spacing between pyramid tranches
        self.first_lift = 20        # opening cargo
        self.tranche = 10           # each add
        self.cooldown_len = 12

        # State
        self.hist = []
        self.vol = None
        self.demand = 0.0
        self.side = 0
        self.extreme = 0.0
        self.extreme_step = 0
        self.entry_step = 0
        self.last_add = 0.0
        self.cooldown_until = 0
        self.last_mid = None

    # ---------- reads ----------
    def _mid(self, obs):
        m = obs.get("mid")
        try:
            m = float(m)
            if math.isfinite(m) and m > 0:
                return m
        except Exception:
            pass
        tp = obs.get("trade_prices") or []
        if tp:
            return float(tp[-1])
        return self.last_mid

    def _physical(self, obs):
        vols = obs.get("trade_volumes") or []
        flow = 0.0
        if vols:
            arr = np.asarray(vols, dtype=float)
            n = len(arr)
            w = np.linspace(0.4, 1.0, n)  # recent liftings count more
            a = float(np.sum(np.abs(arr) * w))
            if a > 0:
                flow = float(np.sum(arr * w)) / a
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = 0.0
        aq = 0.0
        for p, q in bids[:5]:
            bq += float(q)
        for p, q in asks[:5]:
            aq += float(q)
        tank = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0
        return 0.7 * flow + 0.3 * tank

    # ---------- order helpers ----------
    def _chunks(self, side, qty, typ="market", price=None, budget=None):
        out = []
        budget = self.max_orders if budget is None else budget
        while qty > 0 and len(out) < budget:
            q = min(self.max_qty, qty)
            o = {"side": side, "type": typ, "qty": int(q)}
            if typ == "limit":
                o["price"] = round(price, 2)
            out.append(o)
            qty -= q
        return out

    def _flatten(self, pos):
        if pos > 0:
            return self._chunks("sell", pos)
        if pos < 0:
            return self._chunks("buy", -pos)
        return []

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        mid = self._mid(obs)
        if mid is None:
            return []

        if self.last_mid is not None:
            d = abs(mid - self.last_mid)
            self.vol = d if self.vol is None else 0.97 * self.vol + 0.03 * d
        self.last_mid = mid
        if self.vol is None:
            self.vol = self.tick
        vol = max(self.vol, self.tick)

        self.hist.append(mid)
        if len(self.hist) > 600:
            self.hist = self.hist[-600:]

        phys = self._physical(obs)
        self.demand = 0.85 * self.demand + 0.15 * phys

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")

        # If we think we're in a trade but the book says flat, we're flat.
        if self.side != 0 and pos == 0 and step - self.entry_step > 2:
            self.side = 0
            self.cooldown_until = step + self.cooldown_len // 2

        if len(self.hist) <= self.lookback + 1:
            return []

        window = self.hist[-self.lookback - 1:-1]
        hh = max(window)
        ll = min(window)
        orders = []

        # ---------- flat: wait for the barrels to show their hand ----------
        if self.side == 0:
            if pos != 0:
                return self._flatten(pos)
            if step < self.cooldown_until:
                return []
            if mid > hh and self.demand > self.demand_entry:
                self.side = 1
                self.extreme = mid
                self.extreme_step = step
                self.entry_step = step
                self.last_add = mid
                return self._chunks("buy", min(self.first_lift, self.max_pos))
            if mid < ll and self.demand < -self.demand_entry:
                self.side = -1
                self.extreme = mid
                self.extreme_step = step
                self.entry_step = step
                self.last_add = mid
                return self._chunks("sell", min(self.first_lift, self.max_pos))
            return []

        # ---------- in the trade ----------
        s = self.side
        fresh = False
        if (s > 0 and mid > self.extreme) or (s < 0 and mid < self.extreme):
            self.extreme = mid
            self.extreme_step = step
            fresh = True

        age = step - self.entry_step
        stall_limit = self.stall_base + min(self.stall_extra_cap, age // 15)
        stalled = (step - self.extreme_step) > stall_limit

        giveback = self.giveback_mult * vol * math.sqrt(stall_limit)
        if s > 0:
            gave_back = mid < self.extreme - giveback
            flipped = self.demand < -self.demand_flip
        else:
            gave_back = mid > self.extreme + giveback
            flipped = self.demand > self.demand_flip

        if stalled or gave_back or flipped:
            self.side = 0
            self.cooldown_until = step + self.cooldown_len
            return self._flatten(pos)

        # Pyramid only on a fresh extreme, with the physical still behind it.
        spacing = self.add_spacing_mult * vol * math.sqrt(10.0)
        cap = self.max_pos
        if s > 0:
            room = cap - pos
            if (fresh and room > 0 and self.demand > 0.0
                    and mid >= self.last_add + spacing):
                q = min(self.tranche, room)
                if best_ask is not None:
                    orders += self._chunks("buy", q, "limit",
                                           float(best_ask) + self.tick, 1)
                else:
                    orders += self._chunks("buy", q, budget=1)
                self.last_add = mid
            elif pos < self.first_lift // 2 and age <= 3:
                # opening cargo short-filled: top it up
                orders += self._chunks("buy", self.first_lift - pos, budget=2)
        else:
            room = cap + pos
            if (fresh and room > 0 and self.demand < 0.0
                    and mid <= self.last_add - spacing):
                q = min(self.tranche, room)
                if best_bid is not None:
                    orders += self._chunks("sell", q, "limit",
                                           float(best_bid) - self.tick, 1)
                else:
                    orders += self._chunks("sell", q, budget=1)
                self.last_add = mid
            elif -pos < self.first_lift // 2 and age <= 3:
                orders += self._chunks("sell", self.first_lift + pos, budget=2)

        return orders[: self.max_orders]
