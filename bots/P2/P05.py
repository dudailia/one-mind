import math
import numpy as np


class Strategy:
    """
    The storefront tape reader, 1929.

    "The tape never lies, son, and this one is going higher."

    He reads the ticker. When prices climb on swelling volume, the pool is
    accumulating, so he follows them in with everything his margin allows.
    He doesn't sell a winner early. When the stock dips, he averages down,
    because the operators are just shaking out the weak hands.
    He only gets out in two cases. One is when the tape plainly shows the pool
    unloading: heavy selling volume on a falling price, well off the highs.
    The other is when the margin clerk calls, and then he's sold out at market
    whether he likes it or not.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # tape-reading windows (in trades)
        self.short_win = 10
        self.long_win = 30

        # book-keeping for his "cost basis"
        self.last_pos = 0
        self.last_cash = None
        self.avg_cost = 0.0
        self.high_water = 0.0      # highest price seen while holding
        self.last_avgdown_px = None

        # ten-to-one margin: a ~9% drop against the basis wipes out the margin
        self.margin_call_frac = 0.09
        # averaging-down rungs
        self.avgdown_step = 0.015
        # cooldown after a margin call (he goes to borrow money from his brother-in-law)
        self.cooldown = 0
        self.sellout_pending = False

    # ------------------------------------------------------------------ #
    def _update_basis(self, obs):
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        if self.last_cash is None:
            self.last_cash = cash
            self.last_pos = pos
            if pos != 0:
                self.avg_cost = float(obs.get("mid", 0.0))
            return pos

        dpos = pos - self.last_pos
        dcash = cash - self.last_cash
        if dpos != 0:
            fill_px = abs(dcash / dpos) if dpos != 0 else 0.0
            if not (fill_px > 0 and math.isfinite(fill_px)):
                fill_px = float(obs.get("mid", self.avg_cost))
            if self.last_pos >= 0 and pos > self.last_pos:
                # adding to a long
                tot = self.last_pos * self.avg_cost + dpos * fill_px
                self.avg_cost = tot / pos if pos != 0 else 0.0
            elif pos == 0:
                self.avg_cost = 0.0
            elif (self.last_pos > 0 and pos < 0) or (self.last_pos <= 0 and pos < 0 and pos < self.last_pos):
                # flipped or added short (shouldn't happen for him, but stay sane)
                self.avg_cost = fill_px
            # reducing keeps the basis unchanged
        self.last_pos = pos
        self.last_cash = cash
        return pos

    # ------------------------------------------------------------------ #
    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            return []

    def _decide(self, obs):
        pos = self._update_basis(obs)
        mid = float(obs.get("mid", 0.0) or 0.0)
        best_bid = float(obs.get("best_bid", mid) or mid)
        best_ask = float(obs.get("best_ask", mid) or mid)
        if not (mid > 0 and math.isfinite(mid)):
            return []

        prices = np.asarray(obs.get("trade_prices", []) or [], dtype=float)
        vols = np.asarray(obs.get("trade_volumes", []) or [], dtype=float)
        n = min(len(prices), len(vols))
        prices, vols = prices[-n:], vols[-n:]

        orders = []

        if pos > 0:
            self.high_water = max(self.high_water, mid)
        else:
            self.high_water = 0.0
            self.last_avgdown_px = None

        if self.cooldown > 0:
            self.cooldown -= 1

        # ---------------- the margin clerk ---------------- #
        if pos > 0 and self.avg_cost > 0:
            if mid <= self.avg_cost * (1.0 - self.margin_call_frac) or self.sellout_pending:
                self.sellout_pending = True
                remaining = pos
                k = 0
                while remaining > 0 and k < self.max_orders:
                    q = min(self.max_qty, remaining)
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                    remaining -= q
                    k += 1
                self.cooldown = 40
                return orders
        if pos <= 0:
            self.sellout_pending = False

        if n < self.short_win + 2:
            return orders

        # ---------------- read the tape ---------------- #
        sw = min(self.short_win, n)
        lw = min(self.long_win, n)
        recent_p = prices[-sw:]
        recent_v = vols[-sw:]
        older_v = vols[-lw:-sw] if lw > sw else vols[-lw:]

        price_move = (recent_p[-1] - recent_p[0]) / max(recent_p[0], 1e-9)
        recent_abs = np.abs(recent_v).mean() if len(recent_v) else 0.0
        older_abs = np.abs(older_v).mean() if len(older_v) else recent_abs
        volume_swelling = recent_abs > 1.15 * max(older_abs, 1e-9)
        buy_pressure = recent_v.sum()
        upticks = float(np.sum(np.diff(recent_p) > 0))
        downticks = float(np.sum(np.diff(recent_p) < 0))

        pool_buying = (price_move > 0 and buy_pressure > 0 and
                       (volume_swelling or upticks > downticks + 1))
        pool_unloading = (price_move < -0.004 and buy_pressure < 0 and volume_swelling
                          and downticks > upticks + 2)

        room = self.max_pos - pos

        # ---------------- the pool is distributing: get out ---------------- #
        # He doesn't sell a winner early, only when the tape shows the operators dumping
        # and the stock has come well off its top.
        if pos > 0 and pool_unloading and self.high_water > 0 and \
                mid < self.high_water * (1.0 - 0.02):
            q = min(self.max_qty * 3, pos)
            k = 0
            while q > 0 and k < 3:
                qq = min(self.max_qty, q)
                orders.append({"side": "sell", "type": "market", "qty": int(qqer)}) if False else \
                    orders.append({"side": "sell", "type": "market", "qty": int(qq)})
                q -= qq
                k += 1
            return orders

        if self.cooldown > 0:
            return orders

        # ---------------- follow the pool in ---------------- #
        if pool_buying and room > 0:
            strength = 1 + int(volume_swelling) + int(price_move > 0.003)
            q_total = min(room, self.max_qty * strength)
            k = 0
            while q_total > 0 and k < 3:
                qq = min(self.max_qty, q_total)
                orders.append({"side": "buy", "type": "market", "qty": int(qq)})
                q_total -= qq
                room -= qq
                k += 1
            return orders

        # ---------------- average down on the shakeout ---------------- #
        if pos > 0 and room > 0 and self.avg_cost > 0:
            ref = self.last_avgdown_px if self.last_avgdown_px is not None else self.avg_cost
            if mid <= ref * (1.0 - self.avgdown_step) and not pool_unloading:
                q = min(room, self.max_qty)
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
                self.last_avgdown_px = mid
                room -= q
                return orders

        # ---------------- otherwise, leave a bid under the market ---------------- #
        # He sits at the board with an order in for more on any little dip.
        if room > 0 and (price_move >= 0 or pos > 0):
            px = round(max(best_bid, mid - 2 * self.tick), 2)
            if px > 0 and px < best_ask:
                orders.append({"side": "buy", "type": "limit", "price": px,
                               "qty": int(min(room, max(1, self.max_qty // 2)))})

        return orders[: self.max_orders]
