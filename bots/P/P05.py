import math
import numpy as np


class Strategy:
    """
    The tape never lies, son, and this one is going higher.

    A 1929 storefront tape reader. He watches the prints. When volume swells
    on rising prices, the pool is accumulating, so he follows them in. He never
    sells a winner early. When the stock dips, he averages down on his
    ten-to-one margin. He gets out only when the tape screams distribution,
    or when the broker's man taps him on the shoulder with a margin call.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Cost basis tracking. Fills are inferred from position changes.
        self.prev_pos = 0
        self.avg_cost = 0.0
        self.last_px = None

        # Ten-to-one margin. A 10% drop wipes the stake.
        self.margin_ratio = 0.10
        self.avg_down_step = 0.025    # add more every 2.5% under cost
        self.last_add_px = None

        self.cooldown = 0             # steps spent licking wounds after a margin call
        self.peak_since_entry = None

    # ---------- helpers ----------
    def _valid(self, x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _read_tape(self, prices, vols):
        """Return (price_trend, buy_pressure, volume_swell, distribution)."""
        n = len(prices)
        if n < 12:
            return 0.0, 0.0, 1.0, False
        p = np.asarray(prices, dtype=float)
        v = np.asarray(vols, dtype=float)

        recent = min(15, n // 2)
        rp, rv = p[-recent:], v[-recent:]
        op, ov = p[:-recent], v[:-recent]

        base = p[-recent] if p[-recent] > 0 else 1.0
        trend = (rp[-1] - base) / base

        tot = np.sum(np.abs(rv))
        buy_pressure = float(np.sum(rv) / tot) if tot > 0 else 0.0

        recent_vol = float(np.mean(np.abs(rv)))
        old_vol = float(np.mean(np.abs(ov))) if len(ov) > 0 else recent_vol
        swell = recent_vol / old_vol if old_vol > 0 else 1.0

        # Distribution: heavy volume on falling prices with sellers in control.
        distribution = (trend < -0.004) and (buy_pressure < -0.35) and (swell > 1.3)
        return trend, buy_pressure, swell, distribution

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        orders = []
        pos = int(obs.get("position", 0))
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        mid = obs.get("mid")
        prices = list(obs.get("trade_prices") or [])
        vols = list(obs.get("trade_volumes") or [])

        if not self._valid(mid):
            if self._valid(bid) and self._valid(ask):
                mid = 0.5 * (bid + ask)
            elif prices:
                mid = float(prices[-1])
            else:
                self.prev_pos = pos
                return []

        # Infer fills and update the cost basis.
        fill_px = float(prices[-1]) if prices else mid
        dq = pos - self.prev_pos
        if dq != 0:
            if pos == 0:
                self.avg_cost = 0.0
                self.last_add_px = None
                self.peak_since_entry = None
            elif self.prev_pos == 0 or (self.prev_pos > 0) != (pos > 0):
                self.avg_cost = fill_px
                self.last_add_px = fill_px
                self.peak_since_entry = fill_px
            elif abs(pos) > abs(self.prev_pos):
                self.avg_cost = (self.avg_cost * abs(self.prev_pos) + fill_px * abs(dq)) / abs(pos)
            # Partial reductions leave the cost basis alone.
        self.prev_pos = pos

        if pos > 0:
            self.peak_since_entry = max(self.peak_since_entry or mid, mid)

        if self.cooldown > 0:
            self.cooldown -= 1

        trend, buy_pr, swell, distribution = self._read_tape(prices, vols)

        # Any stray short gets bought back. He doesn't short America.
        if pos < 0:
            remaining = -pos
            while remaining > 0 and len(orders) < self.max_orders:
                q = min(self.max_qty, remaining)
                orders.append({"side": "buy", "type": "market", "qty": q})
                remaining -= q
            return orders

        # ---- Margin call: the broker sells you out, no questions asked ----
        if pos > 0 and self.avg_cost > 0:
            drawdown = (self.avg_cost - mid) / self.avg_cost
            if drawdown >= self.margin_ratio:
                remaining = pos
                while remaining > 0 and len(orders) < self.max_orders:
                    q = min(self.max_qty, remaining)
                    orders.append({"side": "sell", "type": "market", "qty": q})
                    remaining -= q
                self.cooldown = 40
                return orders

        # ---- Distribution on the tape: the pool is unloading, get out ----
        if pos > 0 and distribution:
            # Even then he hates to sell; dump in chunks, mostly at market.
            remaining = pos
            n = 0
            while remaining > 0 and len(orders) < self.max_orders and n < 5:
                q = min(self.max_qty, remaining)
                orders.append({"side": "sell", "type": "market", "qty": q})
                remaining -= q
                n += 1
            return orders

        room = self.max_pos - pos
        if room <= 0 or self.cooldown > 0:
            return orders

        # ---- Accumulation: volume swelling on rising prices. Follow the pool ----
        accumulating = trend > 0.002 and buy_pr > 0.2 and swell > 1.1
        if accumulating:
            # Size with conviction: the stronger the tape, the bigger the bet.
            strength = min(1.0, (buy_pr - 0.2) / 0.6 + (swell - 1.1) / 1.5 + trend / 0.02)
            want = int(max(self.max_qty, round(room * max(0.3, strength))))
            want = min(want, room)
            while want > 0 and len(orders) < self.max_orders:
                q = min(self.max_qty, want)
                orders.append({"side": "buy", "type": "market", "qty": q})
                want -= q
            self.last_add_px = mid
            return orders

        # ---- Averaging down: it's on sale, son. The pool will mark it back up ----
        if pos > 0 and self.avg_cost > 0:
            ref = self.last_add_px if self.last_add_px else self.avg_cost
            if mid <= ref * (1.0 - self.avg_down_step) and not (buy_pr < -0.5 and swell > 1.5):
                q = min(self.max_qty * 2, room)
                if self._valid(bid):
                    px = self._round(bid + self.tick)
                    if self._valid(ask) and px >= ask:
                        px = self._round(bid)
                    while q > 0 and len(orders) < self.max_orders:
                        qq = min(self.max_qty, q)
                        orders.append({"side": "buy", "type": "limit", "price": px, "qty": qq})
                        q -= qq
                else:
                    orders.append({"side": "buy", "type": "market", "qty": min(self.max_qty, q)})
                self.last_add_px = mid
                return orders

        # ---- Quiet tape with a mild bullish lean: sit on the bid and nibble ----
        if trend >= 0 and buy_pr > 0.0 and self._valid(bid) and pos < self.max_pos // 2:
            q = min(self.max_qty // 2 or 1, room)
            orders.append({"side": "buy", "type": "limit", "price": self._round(bid), "qty": q})

        # Never sell a winner early. No profit-taking orders, ever.
        return orders
