import math
import numpy as np


class Strategy:
    """
    The Storefront Tape Reader, 1929.

    "The tape never lies, son, and this one is going higher."

    He sits under the quotation board with ten-to-one margin and one belief:
    the big operators leave footprints on the tape. When the prints get fat
    and the price climbs, the pool is taking stock off the market, so you climb
    aboard at the market. You never take a quick profit on a winner, because
    that's how the pool shakes out the small fry. If the price sags while the
    pool is still buying, it's a shakeout, so you buy more and lower your cost.
    He leaves only when one of three things happens:
      1. The tape shows distribution: fat prints on falling prices, with sellers
         hitting bids. That means the pool is unloading on the public.
      2. A margin call. The broker sells him out when his thin stake is gone.
      3. A blow-off after a big run, where he gives back most of a fat paper
         profit. Even he can read that one.
    After a margin call he sits on the bench a while, licking his wounds,
    before he borrows the nerve to go again.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Ten-to-one margin: his stake is a tenth of what he carries.
        self.leverage = 10.0
        # The broker calls him when 85% of that stake is gone.
        self.call_fraction = 0.85

        # Tape-reading windows, counted in prints.
        self.recent_n = 12
        self.min_prints = 20

        # His book of the trade.
        self.avg_cost = 0.0
        self.peak_price = 0.0
        self.adds_down = 0
        self.max_adds_down = 4
        self.last_add_price = 0.0
        self.bench_until = -1
        self.last_pos = 0
        self.conviction = 0.0  # smoothed "the pool is in" reading

    # ------------------------------------------------------------------ tape
    def _read_tape(self, prices, vols):
        n = len(prices)
        if n < self.min_prints:
            return None
        p = np.asarray(prices, dtype=float)
        v = np.asarray(vols, dtype=float)
        a = np.abs(v)

        k = min(self.recent_n, n // 2)
        rec_p, rec_v, rec_a = p[-k:], v[-k:], a[-k:]
        old_a = a[:-k]

        old_mean = old_a.mean() if old_a.size else 0.0
        rec_mean = rec_a.mean()
        swell = rec_mean / old_mean if old_mean > 1e-9 else 1.0

        # Price progress across the recent prints, measured in ticks.
        rise_ticks = (rec_p[-1] - rec_p[0]) / self.tick

        # Whose prints are fat: buyers lifting offers, or sellers hitting bids?
        tot = rec_a.sum()
        imbalance = rec_v.sum() / tot if tot > 1e-9 else 0.0

        # "Big prints": the pool's own lots, far heavier than the usual trade.
        big_cut = np.percentile(a, 80) if n >= 5 else 0.0
        big_mask = rec_a >= max(big_cut, 1e-9)
        big_signed = rec_v[big_mask].sum()
        big_tot = rec_a[big_mask].sum()
        big_bias = big_signed / big_tot if big_tot > 1e-9 else 0.0

        # Is the price climbing on volume? Compare price changes with print size.
        dp = np.diff(rec_p)
        up_vol = rec_a[1:][dp > 0].sum()
        dn_vol = rec_a[1:][dp < 0].sum()
        updown = (up_vol - dn_vol) / (up_vol + dn_vol + 1e-9)

        return {
            "swell": swell,
            "rise": rise_ticks,
            "imb": imbalance,
            "big": big_bias,
            "updown": updown,
            "last": float(p[-1]),
        }

    def _read_book(self, bids, asks):
        # A fat bid underneath is the pool "supporting" the stock.
        bq = sum(q for _, q in bids[:5]) if bids else 0.0
        aq = sum(q for _, q in asks[:5]) if asks else 0.0
        if bq + aq <= 0:
            return 0.0
        return (bq - aq) / (bq + aq)

    # ------------------------------------------------------------- execution
    def _market(self, side, qty):
        orders = []
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, qty)
            orders.append({"side": side, "type": "market", "qty": q})
            qty -= q
        return orders

    def _update_cost(self, pos, price):
        # Keep a rough average cost from changes in position.
        prev = self.last_pos
        if pos == 0:
            self.avg_cost = 0.0
            self.adds_down = 0
            self.peak_price = 0.0
        elif prev <= 0 < pos:
            self.avg_cost = price
            self.peak_price = price
        elif pos > prev > 0:
            added = pos - prev
            self.avg_cost = (self.avg_cost * prev + price * added) / pos
        self.last_pos = pos

    # ------------------------------------------------------------------ tick
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        best_bid = float(obs.get("best_bid", mid) or mid)
        best_ask = float(obs.get("best_ask", mid) or mid)
        prices = list(obs.get("trade_prices", []) or [])
        vols = list(obs.get("trade_volumes", []) or [])
        bids = list(obs.get("bids", []) or [])
        asks = list(obs.get("asks", []) or [])

        if mid <= 0:
            return []
        if len(vols) != len(prices):
            m = min(len(vols), len(prices))
            prices, vols = prices[-m:], vols[-m:]

        fill_ref = best_ask if pos > self.last_pos else (best_bid if pos < self.last_pos else mid)
        self._update_cost(pos, fill_ref if fill_ref > 0 else mid)

        # He's a bull, son. Any short position came from somewhere else and goes now.
        if pos < 0:
            return self._market("buy", -pos)

        tape = self._read_tape(prices, vols)
        if tape is None:
            return []
        book = self._read_book(bids, asks)

        # Accumulation: fat prints, rising price, buyers lifting offers.
        accum = 0.0
        if tape["swell"] > 1.15:
            accum += min(tape["swell"] - 1.0, 1.5)
        if tape["rise"] > 0:
            accum += min(tape["rise"] / 5.0, 1.0)
        accum += 1.2 * tape["imb"] + 0.8 * tape["big"] + 0.6 * tape["updown"]
        accum += 0.3 * book

        # Distribution: fat prints, falling price, sellers hitting bids.
        distrib = (
            tape["swell"] > 1.25
            and tape["rise"] < -2
            and tape["imb"] < -0.3
            and tape["big"] < -0.2
        )

        self.conviction = 0.7 * self.conviction + 0.3 * accum
        pool_buying = accum > 1.4 and tape["rise"] > 0 and tape["imb"] > 0.15
        orders = []

        # ------------------------------------------------- holding a line
        if pos > 0:
            self.peak_price = max(self.peak_price, mid)
            cost = self.avg_cost if self.avg_cost > 0 else mid
            stake = cost * pos / self.leverage
            paper = (mid - cost) * pos

            # Margin call: the broker sells him out, all at the market.
            if paper < -self.call_fraction * stake:
                self.bench_until = step + 40
                self.conviction = 0.0
                return self._market("sell", pos)

            # The pool is unloading on the public. Get out with them, in lots.
            if distrib and self.conviction < 0.5:
                lot = pos if paper < 0 else max(self.max_qty, pos // 2)
                return self._market("sell", min(lot, pos))

            # Blow-off: a fat run, then most of it handed back. Only then does he sell a winner.
            run = self.peak_price - cost
            if run > 0 and run / cost > 0.03:
                given_back = (self.peak_price - mid) / run
                if given_back > 0.6 and tape["imb"] < 0:
                    return self._market("sell", pos)

            # Averaging down: the price sags, but the tape still says the pool is
            # in. "They're shaking out the weak hands, son."
            drop = (cost - mid) / cost
            spacing_ok = self.last_add_price <= 0 or mid < self.last_add_price * (1 - 0.006)
            if (
                drop > 0.008
                and spacing_ok
                and self.adds_down < self.max_adds_down
                and not distrib
                and (tape["big"] > -0.1 or book > 0.1)
                and pos < self.max_pos
            ):
                add = min(self.max_pos - pos, max(self.max_qty, pos))  # double up
                self.adds_down += 1
                self.last_add_price = mid
                return self._market("buy", add)

            # Pyramiding: follow the pool higher. Never sell a winner early.
            if pool_buying and pos < self.max_pos:
                add = min(self.max_pos - pos, 2 * self.max_qty)
                self.last_add_price = mid
                return self._market("buy", add)

            return orders

        # ------------------------------------------------- flat, watching the board
        if step < self.bench_until:
            return []

        if pool_buying and self.conviction > 1.0:
            # Get aboard at the market, and get aboard big.
            size = int(self.max_pos * min(1.0, 0.4 + 0.3 * self.conviction))
            size = max(self.max_qty, min(size, self.max_pos))
            self.adds_down = 0
            self.last_add_price = mid
            return self._market("buy", size)

        # A fat bid under a quiet tape is the pool supporting the stock.
        # Leave a bid on the board to get in cheap.
        if book > 0.35 and tape["big"] > 0.2 and self.conviction > 0.5:
            px = round(best_bid / self.tick) * self.tick
            orders.append({"side": "buy", "type": "limit", "price": round(px, 2), "qty": self.max_qty})

        return orders
