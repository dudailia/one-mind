import math
import numpy as np


class Strategy:
    """
    Tape reader on ten-to-one margin, long side only.
    - Swelling volume on rising prices means the pool is accumulating: follow it in.
    - Pyramid while it goes up, average down when it goes against him.
    - Never sell a winner early: get out only after a big giveback.
    - The only stop on a loser is the broker's margin call.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Ten percent margin; the shop sells him out just before it is gone.
        self.margin_rate = 0.10
        self.call_fraction = 0.85

        self.recent_n = 12
        self.min_prints = 20

        self.prev_pos = 0
        self.prev_cash = None
        self.prev_mid = None
        self.prev_tape = None

        self.avg_cost = 0.0
        self.peak = 0.0
        self.last_buy = 0.0
        self.times_averaged = 0
        self.sigma = 2.0 * self.tick

        self.selling_out = False
        self.sit_out_until = 0

    # ---------- bookkeeping ----------

    def _update_book(self, pos, cash, mid):
        if self.prev_cash is None:
            if pos > 0:
                self.avg_cost = mid
                self.last_buy = mid
                self.peak = mid
        else:
            change = pos - self.prev_pos
            if change > 0 and pos > 0:
                paid = self.prev_cash - cash
                price = paid / change
                if not math.isfinite(price) or price <= 0:
                    price = mid
                old = max(self.prev_pos, 0)
                self.avg_cost = (self.avg_cost * old + price * change) / (old + change)
                self.last_buy = price
                if old == 0:
                    self.peak = mid
                    self.times_averaged = 0
            if pos <= 0:
                self.avg_cost = 0.0
                self.peak = 0.0
                self.last_buy = 0.0
                self.times_averaged = 0
        self.prev_pos = pos
        self.prev_cash = cash

    # ---------- reading the tape ----------

    def _read_tape(self, prices, vols):
        """Returns (move, swell, pressure) for the latest prints vs the older ones."""
        n = min(len(prices), len(vols))
        if n < self.min_prints:
            return None
        p = np.asarray(prices[-n:], dtype=float)
        v = np.asarray(vols[-n:], dtype=float)
        a = np.abs(v)
        k = self.recent_n

        old_w = float(a[:-k].sum())
        new_w = float(a[-k:].sum())
        if old_w <= 0 or new_w <= 0:
            return None

        old_price = float((p[:-k] * a[:-k]).sum()) / old_w
        new_price = float((p[-k:] * a[-k:]).sum()) / new_w
        swell = (new_w / k) / (old_w / (n - k))
        pressure = float(v[-k:].sum()) / new_w
        return new_price - old_price, swell, pressure

    # ---------- order helpers ----------

    def _market(self, side, qty):
        orders = []
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            clip = min(qty, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": clip})
            qty -= clip
        return orders

    def _limit(self, side, price, qty):
        qty = int(min(qty, self.max_qty))
        if qty <= 0 or price <= 0:
            return []
        return [{"side": side, "type": "limit",
                 "price": round(price, 2), "qty": qty}]

    # ---------- main loop ----------

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        if mid is None or not math.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        bid = obs.get("best_bid")
        spread = obs.get("spread")
        if spread is None or not math.isfinite(spread) or spread <= 0:
            spread = self.tick

        self._update_book(pos, cash, mid)

        if self.prev_mid is not None:
            self.sigma = 0.97 * self.sigma + 0.03 * abs(mid - self.prev_mid)
        self.prev_mid = mid
        unit = max(self.sigma, 0.5 * self.tick)

        prices = list(obs.get("trade_prices") or [])
        vols = list(obs.get("trade_volumes") or [])
        tape_now = (prices, vols)
        fresh = tape_now != self.prev_tape
        self.prev_tape = tape_now

        # He does not play the short side; cover anything stray.
        if pos < 0:
            return self._market("buy", -pos)

        # Once he is getting out, he gets all the way out.
        if self.selling_out:
            if pos > 0:
                return self._market("sell", min(pos, 4 * self.max_qty))
            self.selling_out = False

        reading = self._read_tape(prices, vols)
        accumulating = False
        distributing = False
        leaning_up = False
        if reading is not None:
            move, swell, pressure = reading
            threshold = max(self.tick, 1.0 * unit)
            accumulating = move > threshold and swell > 1.15 and pressure > 0.15
            distributing = move < -threshold and swell > 1.15 and pressure < -0.25
            leaning_up = move > 0 and pressure > 0.10

        if pos > 0:
            self.peak = max(self.peak, mid)

            # The margin clerk: the only man who can make him take a loss.
            loss = self.avg_cost - mid
            if loss >= self.call_fraction * self.margin_rate * self.avg_cost:
                self.selling_out = True
                self.sit_out_until = step + 60
                return self._market("sell", min(pos, 4 * self.max_qty))

            # A winner is sold only after a big run has truly broken.
            best_gain = self.peak - self.avg_cost
            gain = mid - self.avg_cost
            big_run = max(12.0 * unit, 8.0 * self.tick, 3.0 * spread)
            if best_gain > big_run and gain > 0:
                given_back = 1.0 - gain / best_gain
                if (given_back > 0.5 and distributing) or given_back > 0.8:
                    self.selling_out = True
                    self.sit_out_until = step + 15
                    return self._market("sell", min(pos, 4 * self.max_qty))

        if step < self.sit_out_until:
            return []

        room = self.max_pos - pos
        if room <= 0:
            return []

        # Flat: get aboard.
        if pos == 0:
            if accumulating and fresh:
                return self._market("buy", min(room, 3 * self.max_qty))
            if leaning_up and bid is not None:
                return self._limit("buy", float(bid), min(room, self.max_qty))
            return []

        # Against him: the pool is only shaking out the weak hands. Buy more,
        # and buy bigger each time down.
        down_step = max(6.0 * unit, 4.0 * self.tick, 2.0 * spread)
        if mid < self.avg_cost and mid <= self.last_buy - down_step:
            self.times_averaged += 1
            self.peak = mid
            self.last_buy = mid
            lot = self.max_qty * min(1 + self.times_averaged, 4)
            return self._market("buy", min(room, lot))

        # With him: pyramid as long as the tape keeps telling him to.
        up_step = max(1.0 * unit, self.tick)
        if accumulating and fresh and mid >= self.last_buy + up_step:
            return self._market("buy", min(room, 2 * self.max_qty))

        # Ahead and the tape still leans up: leave a bid in for a bit more.
        if leaning_up and mid > self.avg_cost and bid is not None:
            return self._limit("buy", float(bid), min(room, self.max_qty // 2))

        # Otherwise sit tight.
        return []
