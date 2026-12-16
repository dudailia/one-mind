import math
import numpy as np


class Strategy:
    """
    A retired schoolteacher trading with friends during a boom.

    - Long only. Shorting is "not for ordinary people".
    - Watches the price go up and listens to the friends' chatter
      (the recent buy/sell pressure), then joins in, usually a bit late.
    - Pays up to get in: limit orders at or just above the ask.
    - Gets more confident as the price keeps rising and adds more.
    - Takes small profits quickly ("a bird in the hand"), but only
      trims part of the position because the boom "has further to go".
    - Holds losers and averages down ("it's cheap now, the market will
      be supported"), until a real crash plus selling panic in the
      group makes her dump everything at market.
    - After a panic sale she sits out for a while, then gets pulled
      back in by the next rally.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.avg_cost = 0.0
        self.last_pos = 0
        self.peak = None
        self.chatter = 0.0
        self.cooldown = 0
        self.last_avg_down_step = -1000
        self.last_take_profit_step = -1000
        self.last_buy_step = -1000

    # ---------- helpers ----------
    def _ok(self, x):
        try:
            return x is not None and not math.isnan(float(x)) and float(x) > 0
        except Exception:
            return False

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _split(self, side, typ, qty, price=None):
        orders = []
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_q)
            o = {"side": side, "type": typ, "qty": int(q)}
            if typ == "limit":
                o["price"] = float(price)
            orders.append(o)
            qty -= q
        return orders

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            return []

    def _decide(self, obs):
        step = int(obs.get("step", 0))
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))

        if not self._ok(mid):
            self.last_pos = pos
            return []
        mid = float(mid)

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        best_bid = float(best_bid) if self._ok(best_bid) else mid - self.tick
        best_ask = float(best_ask) if self._ok(best_ask) else mid + self.tick

        # --- bookkeeping: her rough idea of what she paid ---
        delta = pos - self.last_pos
        if pos <= 0:
            self.avg_cost = 0.0
            self.peak = None
        elif delta > 0:
            fill_px = best_ask if self.last_pos >= 0 else mid
            if self.last_pos <= 0:
                self.avg_cost = fill_px
            else:
                self.avg_cost = (self.avg_cost * self.last_pos + fill_px * delta) / pos
        self.last_pos = pos

        if pos > 0:
            self.peak = mid if self.peak is None else max(self.peak, mid)

        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]

        if self.cooldown > 0:
            self.cooldown -= 1

        # --- the friends' chatter: smoothed buy/sell pressure, lagging ---
        vols = obs.get("trade_volumes") or []
        if len(vols) > 0:
            v = np.asarray(vols, dtype=float)
            tot = float(np.sum(np.abs(v)))
            imb = float(np.sum(v)) / tot if tot > 0 else 0.0
        else:
            imb = 0.0
        self.chatter = 0.92 * self.chatter + 0.08 * imb

        if len(self.mids) < 31:
            return []

        m = np.asarray(self.mids[-120:], dtype=float)
        rets = np.diff(m) / m[:-1]
        sig = float(np.std(rets)) if len(rets) > 5 else 0.001
        unit = max(sig * math.sqrt(30.0), 0.002)  # "a normal move"

        mom_short = mid / self.mids[-10] - 1.0
        mom_long = mid / self.mids[-30] - 1.0

        orders = []
        room = self.max_pos - max(pos, 0)

        # ---------- already holding ----------
        if pos > 0 and self.avg_cost > 0:
            pnl = mid / self.avg_cost - 1.0
            dd = mid / self.peak - 1.0 if self.peak else 0.0

            # Panic: crash and everyone in the group is selling,
            # or the loss has become unbearable.
            if (dd < -3.0 * unit and self.chatter < -0.08) or pnl < -5.0 * unit:
                orders = self._split("sell", "market", pos)
                self.cooldown = 80
                return orders

            # Small quick profit: lock in a bit when the rise stalls.
            if (pnl > 1.5 * unit and mom_short < 0
                    and step - self.last_take_profit_step > 15):
                q = max(1, int(round(pos * 0.3)))
                self.last_take_profit_step = step
                return self._split("sell", "limit", q, self._round(best_bid))

            # Big profit and the chatter turned sour: sell more, still not all.
            if pnl > 3.0 * unit and self.chatter < -0.05:
                q = max(1, int(round(pos * 0.5)))
                return self._split("sell", "limit", q, self._round(best_bid))

            # Losing but not panicking: average down, bargain hunting at the bid.
            if (-4.0 * unit < pnl < -1.0 * unit and self.chatter > -0.1
                    and step - self.last_avg_down_step > 25 and room > 0):
                q = min(room, 3 + int(np.random.randint(0, 3)))
                self.last_avg_down_step = step
                return self._split("buy", "limit", q, self._round(best_bid))

        # ---------- joining the rally ----------
        if self.cooldown == 0 and room > 0:
            rising = mom_long > 0.8 * unit and mom_short > 0
            friends_buying = self.chatter > 0.05
            if rising and friends_buying and step - self.last_buy_step > 3:
                # The more it has gone up and the louder the talk, the more she buys.
                enthusiasm = (mom_long / unit) + 5.0 * self.chatter
                q = int(min(room, max(2, round(2 + 2.5 * enthusiasm))))
                q = min(q, 2 * self.max_q)
                px = self._round(best_ask + self.tick)
                self.last_buy_step = step
                orders = self._split("buy", "limit", q, px)

        return orders
