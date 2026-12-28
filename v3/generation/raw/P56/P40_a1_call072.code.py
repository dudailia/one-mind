import math
import numpy as np


class Strategy:
    """
    NYSE specialist, one stock, one post.
    - Always make a two-sided market, even when it hurts.
    - Lean against imbalance: bigger bid when sellers flood in, bigger offer
      when buyers rush.
    - Let price move in orderly steps: space the bids and offers by how fast
      the stock is moving, and keep some buying power in reserve.
    - Work inventory off passively into the other side's demand. Never dump
      stock into a falling market or chase it in a rising one.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_mid = None
        self.slow = None            # where the stock has been trading
        self.vol = 2.0 * self.tick  # typical move per step
        self.last_stand = -1000     # last step I stepped in aggressively

        self.levels = 3
        self.ladder_weights = (0.5, 0.8, 1.0)  # more size further down the book

    @staticmethod
    def _ok(x):
        return x is not None and math.isfinite(x) and x > 0

    def _floor(self, p):
        return int(math.floor(p / self.tick + 1e-6))

    def _ceil(self, p):
        return int(math.ceil(p / self.tick - 1e-6))

    def _flow(self, obs):
        """Recency-weighted order imbalance on the tape, from -1 to +1."""
        vols = obs.get("trade_volumes") or []
        if len(vols) == 0:
            return 0.0
        v = np.asarray(vols[-30:], dtype=float)
        w = 0.9 ** np.arange(len(v) - 1, -1, -1)
        total = float(np.sum(w * np.abs(v)))
        if total <= 0:
            return 0.0
        return float(np.sum(w * v)) / total

    def on_tick(self, obs: dict) -> list:
        tick = self.tick
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")

        # If the book is bare, work from the last sale or the last known price.
        if not self._ok(mid):
            tape = obs.get("trade_prices") or []
            if self._ok(bb):
                mid = bb
            elif self._ok(ba):
                mid = ba
            elif len(tape) > 0 and self._ok(tape[-1]):
                mid = tape[-1]
            elif self.prev_mid is not None:
                mid = self.prev_mid
            else:
                return []
        mid = float(mid)
        has_bid = self._ok(bb)
        has_ask = self._ok(ba)
        bb = float(bb) if has_bid else mid - 3 * tick
        ba = float(ba) if has_ask else mid + 3 * tick
        spread = max(ba - bb, tick)

        # Update my read of the stock.
        if self.prev_mid is None:
            self.prev_mid = mid
            self.slow = mid
        change = mid - self.prev_mid
        self.prev_mid = mid
        rate = 0.15 if abs(change) > self.vol else 0.04
        self.vol += rate * (abs(change) - self.vol)
        self.vol = max(self.vol, 0.25 * tick)
        self.slow += 0.03 * (mid - self.slow)

        flow = self._flow(obs)
        inv = pos / float(max(self.max_pos, 1))

        # Quote around the market, shaded against my own inventory.
        half = max(0.5 * tick, 0.35 * spread, 0.6 * self.vol)
        shade = inv * (1.5 * tick + 1.5 * self.vol + 0.25 * spread)
        centre = mid - shade

        bid_t = self._floor(centre - half)
        ask_t = self._ceil(centre + half)

        # Quotes stay passive: I provide the market, I don't cross it.
        if has_ask:
            bid_t = min(bid_t, self._floor(ba) - 1)
        if has_bid:
            ask_t = max(ask_t, self._ceil(bb) + 1)
        if ask_t <= bid_t:
            ask_t = bid_t + 1

        # Price continuity: gaps between levels widen as the stock speeds up.
        gap = max(1, int(round(1.2 * self.vol / tick)))

        # Lean into the imbalance, and lean off as inventory builds.
        buy_lean = 1.0 + 0.8 * max(0.0, -flow) - 0.4 * max(0.0, flow)
        sell_lean = 1.0 + 0.8 * max(0.0, flow) - 0.4 * max(0.0, -flow)
        buy_room = 1.0 - 0.85 * max(0.0, inv) + 0.5 * max(0.0, -inv)
        sell_room = 1.0 - 0.85 * max(0.0, -inv) + 0.5 * max(0.0, inv)

        base = 0.6 * self.max_qty
        buy_cap = max(0, self.max_pos - pos)
        sell_cap = max(0, self.max_pos + pos)
        orders = []

        # When the stock breaks far from where it has been trading and nobody
        # else will take the other side, step in: buys only on a down move,
        # sells only on an up move, small size, with reserves left over.
        dislocation = mid - self.slow
        threshold = max(6.0 * tick, 5.0 * self.vol, 2.0 * spread)
        if step > 20 and step - self.last_stand >= 5:
            q = max(1, int(0.4 * self.max_qty))
            if (dislocation < -threshold and flow < -0.25 and change < 0
                    and inv < 0.4 and has_ask):
                q = min(q, buy_cap)
                if q > 0:
                    price_t = self._ceil(ba)
                    orders.append(self._limit("buy", price_t, q))
                    buy_cap -= q
                    # Keep my own offers above my own bid.
                    ask_t = max(ask_t, price_t + 1)
                    self.last_stand = step
            elif (dislocation > threshold and flow > 0.25 and change > 0
                    and inv > -0.4 and has_bid):
                q = min(q, sell_cap)
                if q > 0:
                    price_t = self._floor(bb)
                    orders.append(self._limit("sell", price_t, q))
                    sell_cap -= q
                    bid_t = min(bid_t, price_t - 1)
                    self.last_stand = step

        # The two-sided market, best levels first.
        for i in range(self.levels):
            weight = self.ladder_weights[i]

            q = int(round(base * weight * buy_lean * buy_room))
            q = min(max(q, 1), self.max_qty, buy_cap)
            price_t = bid_t - i * gap
            if q > 0 and price_t > 0:
                orders.append(self._limit("buy", price_t, q))
                buy_cap -= q

            q = int(round(base * weight * sell_lean * sell_room))
            q = min(max(q, 1), self.max_qty, sell_cap)
            price_t = ask_t + i * gap
            if q > 0 and price_t > 0:
                orders.append(self._limit("sell", price_t, q))
                sell_cap -= q

        return orders[: self.max_orders]

    def _limit(self, side, price_ticks, qty):
        return {
            "side": side,
            "type": "limit",
            "price": round(price_ticks * self.tick, 6),
            "qty": int(qty),
        }
