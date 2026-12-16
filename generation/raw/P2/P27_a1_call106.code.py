import math
import numpy as np


class Strategy:
    """
    Holding the line.

    The funds are short. Every sharp ramp on FLSH is the squeeze starting,
    and when it rips we pile in with everything we've got, at market, no
    haggling over pennies. Once we're in, we don't sell. A red candle is
    them trying to shake us out. Selling is surrender.

    The one exception is the moon: if the squeeze actually detonates and
    price goes parabolic far above our cost basis, we ring the bell on a
    small slice. That's not paper hands, that's tendies. Core position
    stays, always.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.hist_len = 200

        # Squeeze detection
        self.fast_win = 5
        self.slow_win = 30
        self.ramp_threshold = 0.004   # 0.4% pop over the fast window counts as a ramp
        self.flow_threshold = 0.15    # net buy pressure on the tape

        # Cost basis tracking
        self.avg_cost = 0.0
        self.last_pos = 0
        self.last_cash = None

        # Moon exit settings, hit rarely if ever
        self.moon_multiple = 1.60     # +60% over cost basis
        self.moon_slice = 0.10        # ring the bell on 10% max
        self.core_floor = 0.70        # never go below 70% of max position once loaded
        self.moon_bells = 0
        self.max_bells = 2

    def _update_cost(self, pos, cash):
        if self.last_cash is None:
            self.last_cash = cash
            self.last_pos = pos
            if pos > 0 and self.avg_cost <= 0:
                self.avg_cost = self.mids[-1] if self.mids else 0.0
            return
        dq = pos - self.last_pos
        dc = cash - self.last_cash
        if dq > 0:
            fill_px = -dc / dq if dq != 0 else 0.0
            if fill_px <= 0 or not math.isfinite(fill_px):
                fill_px = self.mids[-1] if self.mids else self.avg_cost
            prev = max(self.last_pos, 0)
            if prev + dq > 0:
                self.avg_cost = (self.avg_cost * prev + fill_px * dq) / (prev + dq)
        elif pos <= 0:
            self.avg_cost = 0.0
        self.last_pos = pos
        self.last_cash = cash

    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            mid = float(obs.get("mid", 0.0) or 0.0)
            best_bid = float(obs.get("best_bid", 0.0) or 0.0)
            best_ask = float(obs.get("best_ask", 0.0) or 0.0)
            pos = int(obs.get("position", 0))
            cash = float(obs.get("cash", 0.0))

            if mid <= 0 or not math.isfinite(mid):
                if best_bid > 0 and best_ask > 0:
                    mid = 0.5 * (best_bid + best_ask)
                else:
                    return orders

            self.mids.append(mid)
            if len(self.mids) > self.hist_len:
                self.mids = self.mids[-self.hist_len:]

            self._update_cost(pos, cash)

            # Never short a squeeze stock. If somehow short, cover immediately.
            if pos < 0:
                need = -pos
                n = 0
                while need > 0 and n < self.max_orders:
                    q = min(self.max_qty, need)
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
                    need -= q
                    n += 1
                return orders

            prices = list(obs.get("trade_prices", []) or [])
            vols = list(obs.get("trade_volumes", []) or [])

            # Ramp signal from tape and from mid history
            ramp = 0.0
            if len(prices) >= self.fast_win + 1:
                p0 = float(prices[-self.fast_win - 1])
                if p0 > 0:
                    ramp = prices[-1] / p0 - 1.0
            if len(self.mids) >= self.fast_win + 1:
                m0 = self.mids[-self.fast_win - 1]
                if m0 > 0:
                    ramp = max(ramp, mid / m0 - 1.0)

            trend = 0.0
            if len(self.mids) >= self.slow_win:
                base = float(np.mean(self.mids[-self.slow_win:]))
                if base > 0:
                    trend = mid / base - 1.0

            flow = 0.0
            if vols:
                recent = np.array(vols[-20:], dtype=float)
                tot = float(np.sum(np.abs(recent)))
                if tot > 0:
                    flow = float(np.sum(recent)) / tot

            squeeze_on = (ramp >= self.ramp_threshold and flow >= -0.05) or \
                         (flow >= self.flow_threshold and ramp > 0 and trend > 0)
            big_squeeze = ramp >= 2.5 * self.ramp_threshold or \
                          (flow >= 0.4 and ramp > 0)

            room = self.max_pos - pos

            if squeeze_on and room > 0:
                # All in. Market orders, as many as the rules allow.
                if big_squeeze:
                    budget = room
                else:
                    budget = min(room, self.max_qty * max(3, self.max_orders // 2))
                n = 0
                while budget > 0 and n < self.max_orders:
                    q = min(self.max_qty, budget)
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
                    budget -= q
                    n += 1
                return orders

            # Moon check: only parabolic strength, never on a dip.
            if (pos > 0 and self.avg_cost > 0 and self.moon_bells < self.max_bells
                    and mid >= self.avg_cost * self.moon_multiple
                    and ramp > 0 and flow > 0):
                floor = int(self.core_floor * self.max_pos)
                sellable = pos - floor
                q = min(self.max_qty, int(math.ceil(self.moon_slice * pos)), sellable)
                if q > 0 and best_ask > 0:
                    # Sell into strength above the market, never dumping.
                    px = round(best_ask + 2 * self.tick, 2)
                    orders.append({"side": "sell", "type": "limit", "price": px, "qty": int(q)})
                    self.moon_bells += 1
                return orders

            # Quiet tape: if we're not loaded yet, sit a bid to scoop shares
            # while strength holds. Never chasing down, never selling.
            if room > 0 and best_bid > 0 and trend >= 0 and flow >= 0:
                q = min(self.max_qty, room)
                px = round(best_bid + self.tick, 2)
                if best_ask > 0 and px >= best_ask:
                    px = round(best_bid, 2)
                orders.append({"side": "buy", "type": "limit", "price": px, "qty": int(q)})

            # Dip? Hold the line. No sell orders. Ever.
            return orders
        except Exception:
            return []
