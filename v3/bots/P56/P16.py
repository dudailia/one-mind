import math
import numpy as np


class Strategy:
    """
    "I get paid to be the house, right up until the house burns."

    Floor market maker, no options here, so the short-premium book is made
    synthetically: quote both sides, sell rallies and buy dips around fair
    value, lean on inventory to stay hedged. That is short gamma. When the tape
    moves unusually far, cut everything, stand aside, and come back smaller.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # What I think it's worth, and how much it normally wobbles
        self.fair = None
        self.last_mid = None
        self.mids = []
        self.var_fast = None
        self.var_slow = None
        self.range_var = None
        self.n = 0

        # House rules
        self.warmup = 25
        self.soft_limit = 0.6 * self.max_pos   # normal book, never the full limit
        self.gap_sigma = 6.0                   # one-step shock
        self.run_sigma = 4.0                   # ten-step run
        self.vol_ratio = 2.6                   # fast vol versus normal vol
        self.cooldown_len = 40

        # Fire state
        self.cooldown = 0
        self.size_mult = 1.0
        self.peak_equity = None

    # ---------- helpers ----------

    def _sigma(self):
        floor = 0.5 * self.tick
        if self.var_slow is None:
            return floor
        return max(math.sqrt(self.var_slow), floor)

    def _update(self, mid, obs):
        if self.last_mid is None:
            self.last_mid = mid
            self.fair = mid
            self.var_fast = self.tick ** 2
            self.var_slow = self.tick ** 2
            self.range_var = (3.0 * self.tick) ** 2
            self.mids = [mid]
            return 0.0, 0.0

        sigma = self._sigma()
        move = mid - self.last_mid
        run = mid - self.mids[-10] if len(self.mids) >= 10 else 0.0

        # Clip what enters normal vol so one shock doesn't become "normal"
        a_slow = 0.06 if self.n < self.warmup else 0.01
        clipped = max(-4.0 * sigma, min(4.0 * sigma, move))
        self.var_fast += 0.15 * (move * move - self.var_fast)
        self.var_slow += a_slow * (clipped * clipped - self.var_slow)

        # Fair value: slow average of the mid, nudged by where size printed
        anchor = mid
        prices = obs.get("trade_prices") or []
        vols = obs.get("trade_volumes") or []
        k = min(len(prices), len(vols))
        if k >= 5:
            p = np.asarray(prices[-k:], dtype=float)
            v = np.abs(np.asarray(vols[-k:], dtype=float))
            total = float(v.sum())
            if total > 0:
                anchor = 0.7 * mid + 0.3 * float((p * v).sum()) / total
        self.fair += 0.03 * (anchor - self.fair)

        dev = mid - self.fair
        self.range_var += 0.02 * (dev * dev - self.range_var)

        self.last_mid = mid
        self.mids.append(mid)
        if len(self.mids) > 60:
            self.mids.pop(0)

        return move / sigma, run / (sigma * math.sqrt(10.0))

    def _flatten(self, pos):
        """Get me out. I don't care about the price."""
        orders = []
        left = abs(pos)
        side = "sell" if pos > 0 else "buy"
        while left > 0 and len(orders) < self.max_orders:
            q = min(left, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            left -= q
        return orders

    def _on_fire(self, move_z, run_z):
        if self.n < self.warmup:
            return False
        floor = self.tick
        fast = math.sqrt(max(self.var_fast, 0.0))
        slow = max(self._sigma(), floor)
        # Rescale so a dead-quiet tape doesn't make a two-tick move a "crash"
        scale = self._sigma() / slow
        if abs(move_z) * scale > self.gap_sigma:
            return True
        if abs(run_z) * scale > self.run_sigma:
            return True
        return fast / slow > self.vol_ratio

    # ---------- main loop ----------

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        pos = int(obs.get("position") or 0)
        cash = float(obs.get("cash") or 0.0)

        if mid is None or not math.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)
        if bid is None or not math.isfinite(bid) or bid <= 0:
            bid = mid - self.tick
        if ask is None or not math.isfinite(ask) or ask <= 0:
            ask = mid + self.tick
        bid, ask = float(bid), float(ask)

        move_z, run_z = self._update(mid, obs)
        self.n += 1
        sigma = self._sigma()

        equity = cash + pos * mid
        if self.peak_equity is None:
            self.peak_equity = equity
        self.peak_equity = max(self.peak_equity, equity)

        # --- Is the house burning? ---
        fire = self._on_fire(move_z, run_z)
        pain = self.soft_limit * max(sigma, self.tick) * 12.0
        hurt = (self.peak_equity - equity) > pain

        if fire or hurt:
            if self.cooldown == 0:
                self.size_mult = max(0.3, 0.5 * self.size_mult)
            self.cooldown = self.cooldown_len
            self.peak_equity = equity

        if self.cooldown > 0:
            self.cooldown -= 1
            # The old range is gone; learn the new price and the new vol
            self.fair += 0.15 * (mid - self.fair)
            self.var_slow += 0.03 * (self.var_fast - self.var_slow)
            if self.cooldown == 0:
                self.fair = mid
                self.range_var = max(self.range_var, (3.0 * sigma) ** 2)
                self.peak_equity = equity
            return self._flatten(pos)

        # Confidence creeps back slowly after a bad one
        self.size_mult = min(1.0, self.size_mult + 0.001)

        # --- Business as usual: fade the wobble ---
        range_sd = max(math.sqrt(self.range_var), 2.0 * self.tick, 1.5 * sigma)
        z = (mid - self.fair) / range_sd
        limit = max(self.max_qty, int(self.soft_limit * self.size_mult))

        if self.n < self.warmup:
            target = 0.0
            limit = min(limit, 2 * self.max_qty)
        else:
            target = -max(-1.0, min(1.0, z / 2.5)) * 0.8 * limit

        # Heat widens my market: protection costs more when people want it
        fast = math.sqrt(max(self.var_fast, 0.0))
        heat = max(1.0, min(2.5, fast / max(sigma, self.tick)))
        half = max(self.tick, 0.7 * sigma * heat)

        # Shade the quote toward the inventory I actually want
        excess = (pos - target) / float(limit)
        reservation = mid - excess * 1.5 * max(sigma, self.tick)

        my_bid = reservation - half
        my_ask = reservation + half

        # Improve by a tick if there's room, but never cross with a quote
        room = (ask - bid) > 2.5 * self.tick
        top_bid = bid + self.tick if room else bid
        top_ask = ask - self.tick if room else ask
        my_bid = min(my_bid, top_bid)
        my_ask = max(my_ask, top_ask)

        bid_ticks = int(math.floor(my_bid / self.tick + 1e-6))
        ask_ticks = int(math.ceil(my_ask / self.tick - 1e-6))
        if ask_ticks <= bid_ticks:
            ask_ticks = bid_ticks + 1

        orders = []
        buy_room = max(0, limit - pos)
        sell_room = max(0, limit + pos)

        # --- Delta hedge: too far off the book I want, pay the spread ---
        gap = target - pos
        if abs(gap) > 0.7 * limit and (ask - bid) <= max(4 * self.tick, 3 * sigma):
            q = int(min(self.max_qty, abs(gap) - 0.5 * limit))
            if gap > 0:
                q = min(q, buy_room)
                if q > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
                    buy_room -= q
            else:
                q = min(q, sell_room)
                if q > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                    sell_room -= q

        # --- Layered two-sided market ---
        base = max(1, int(round(self.max_qty * 0.7 * self.size_mult)))
        step = max(1, int(round(0.8 * sigma * heat / self.tick)))

        for layer in range(3):
            size = min(self.max_qty, base + layer)

            qb = int(min(size, buy_room))
            pb = bid_ticks - layer * step
            if qb > 0 and pb > 0 and len(orders) < self.max_orders:
                orders.append({
                    "side": "buy",
                    "type": "limit",
                    "price": round(pb * self.tick, 2),
                    "qty": qb,
                })
                buy_room -= qb

            qs = int(min(size, sell_room))
            ps = ask_ticks + layer * step
            if qs > 0 and len(orders) < self.max_orders:
                orders.append({
                    "side": "sell",
                    "type": "limit",
                    "price": round(ps * self.tick, 2),
                    "qty": qs,
                })
                sell_room -= qs

        return orders[: self.max_orders]
