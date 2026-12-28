import math
import numpy as np


class Strategy:
    """
    Weekend punter on spec miners. One good drill hole and I'm retired.
    - Long only: a discount broker account doesn't short, and nobody retires shorting.
    - Buys breakouts to new highs when volume goes berserk, paying up to get set.
    - Adds to winners, never averages down.
    - Wide stop, wider trail. Sells some into a big spike to "free carry" the rest.
    - Now and then buys a lottery ticket on nothing but a whisper.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = max(1, int(params.get("max_order_qty", 10)))
        self.max_orders = max(1, int(params.get("max_orders_per_tick", 10)))

        self.lookback = 40          # the "chart" he watches
        self.warmup = 25
        self.vol_mult = 1.8         # volume spike versus normal
        self.first_bite = 0.6       # share of max position on the first buy
        self.add_bite = 0.2         # each pyramid add
        self.whisper_prob = 0.004   # random hot tip from the forum
        self.bored_steps = 300      # dead money limit

        self.mids = []
        self.vols = []
        self.flows = []
        self.prev_prices = []
        self.prev_sizes = []

        self.last_pos = 0
        self.last_cash = None
        self.avg = 0.0
        self.peak = 0.0
        self.entry_step = 0
        self.last_add = 0.0
        self.free_carried = False
        self.target = 0
        self.chase_until = -1
        self.selling_to = None
        self.cooldown_until = 0

    # ---------- reading the tape ----------
    def _new_trades(self, prices, sizes):
        """Work out which prints on the tape are new since last look."""
        n_old, n_new = len(self.prev_prices), len(prices)
        if n_old == 0:
            fresh = n_new
        elif n_new > n_old and n_new < 50:
            fresh = n_new - n_old
        else:
            fresh = n_new
            for k in range(max(0, n_new - n_old), n_new):
                keep = n_new - k
                if (self.prev_prices[-keep:] == prices[:keep]
                        and self.prev_sizes[-keep:] == sizes[:keep]):
                    fresh = k
                    break
        self.prev_prices = prices
        self.prev_sizes = sizes
        return sizes[n_new - fresh:] if fresh > 0 else []

    def _swing(self):
        """A normal-sized wiggle, in price terms."""
        m = np.array(self.mids[-120:])
        if len(m) < 10:
            return 5 * self.tick
        sd = float(np.std(np.diff(m)))
        return max(4 * self.tick, sd * math.sqrt(25.0))

    # ---------- keeping track of the punt ----------
    def _book_fills(self, pos, cash, mid, step):
        if self.last_cash is None:
            self.last_cash = cash
            self.last_pos = pos
            if pos > 0:
                self.avg = self.peak = self.last_add = mid
                self.entry_step = step
            return
        d = pos - self.last_pos
        if d > 0 and pos > 0:
            paid = (self.last_cash - cash) / d
            if not (0.5 * mid < paid < 1.5 * mid):
                paid = mid
            old = max(self.last_pos, 0)
            if old == 0:
                self.avg = paid
                self.peak = mid
                self.entry_step = step
                self.free_carried = False
            else:
                self.avg = (self.avg * old + paid * d) / (old + d)
            self.last_add = mid
        if pos <= 0 and self.last_pos > 0:
            self.free_carried = False
            self.target = 0
        self.last_pos = pos
        self.last_cash = cash

    # ---------- orders ----------
    def _slice(self, side, qty, price=None):
        orders = []
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_qty)
            o = {"side": side, "type": "market" if price is None else "limit",
                 "qty": q}
            if price is not None:
                o["price"] = round(price, 2)
            orders.append(o)
            qty -= q
        return orders

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        mid = obs.get("mid")
        if mid is None or not math.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))

        prices = list(obs.get("trade_prices") or [])
        sizes = list(obs.get("trade_volumes") or [])
        fresh = self._new_trades(prices, sizes)
        self.vols.append(float(sum(abs(v) for v in fresh)))
        self.flows.append(float(sum(fresh)))
        self._book_fills(pos, cash, mid, step)

        prior = self.mids[-self.lookback:]
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-200:]
            self.vols = self.vols[-200:]
            self.flows = self.flows[-200:]

        # Never meant to be short; square it up if it somehow happens
        if pos < 0:
            return self._slice("buy", -pos)

        swing = self._swing()

        # Finish a sell that's already been decided
        if self.selling_to is not None:
            if pos > self.selling_to:
                return self._slice("sell", pos - self.selling_to)
            self.selling_to = None

        # ---------- holding a ticket ----------
        if pos > 0:
            self.peak = max(self.peak, mid)
            gain = mid - self.avg
            best = self.peak - self.avg

            # The hole was a duster
            if gain < -2.5 * swing:
                return self._dump(pos, step, 30)

            # It ran and now it's rolled over properly
            if best > 3.0 * swing and self.peak - mid > 3.0 * swing:
                return self._dump(pos, step, 15)

            # Dead money, find another story
            if step - self.entry_step > self.bored_steps and best < 1.5 * swing:
                return self._dump(pos, step, 15)

            # Big spike: sell a chunk, free carry the rest to the moon
            if not self.free_carried and gain > 6.0 * swing and pos >= 10:
                self.free_carried = True
                self.chase_until = -1
                self.target = 0
                self.selling_to = pos - int(pos * 0.4)
                return self._slice("sell", pos - self.selling_to)

            # It's running: back up the truck
            if (not self.free_carried and pos < self.max_pos
                    and step > self.chase_until
                    and mid > self.last_add + 0.8 * swing and gain > 0):
                add = max(1, int(self.max_pos * self.add_bite))
                self.target = min(self.max_pos, pos + add)
                self.chase_until = step + 3

        # ---------- hunting for the next one ----------
        elif (step > self.chase_until and step >= self.cooldown_until
              and len(prior) >= self.warmup):
            recent = float(np.mean(self.vols[-3:]))
            base = self.vols[-self.lookback - 3:-3]
            normal = float(np.mean(base)) if base else 0.0
            spike = recent > 0 and recent > self.vol_mult * normal
            buyers = sum(self.flows[-3:]) > 0
            breakout = mid > max(prior) + 0.5 * self.tick

            if breakout and spike and buyers:
                self.target = max(1, int(self.max_pos * self.first_bite))
                self.chase_until = step + 4
            elif np.random.random() < self.whisper_prob:
                # Bloke at the pub reckons the assays are due Monday
                self.target = max(1, int(self.max_pos * 0.3))
                self.chase_until = step + 4

        # ---------- chase it ----------
        if step <= self.chase_until and pos < self.target:
            ask = obs.get("best_ask")
            if ask is None or not math.isfinite(ask) or ask <= 0:
                return []
            pay_up = float(ask) + 3 * self.tick
            return self._slice("buy", min(self.target, self.max_pos) - pos, pay_up)

        return []

    def _dump(self, pos, step, wait):
        self.selling_to = 0
        self.target = 0
        self.chase_until = -1
        self.cooldown_until = step + wait
        return self._slice("sell", pos)
