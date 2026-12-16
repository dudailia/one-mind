import math
import numpy as np


class Strategy:
    """
    The small-town value investor.

    Intrinsic value is estimated slowly and patiently from a long
    average of where the stock has actually traded. The market's mood
    is measured as how far price has wandered from that value, scaled
    by how far it usually wanders. When price is far below value, buy
    a little at a time, never paying up. When it is far above, sell
    what is owned. Everything in between is noise and gets ignored.

    Long only and never on margin: no shorting, and no buying beyond
    the cash in the account.

    "Most days the market offers me nothing, and I take it."
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Patience: how many steps of reading before forming an opinion.
        self.warmup = 300
        # A slow hand on the value estimate (half-life of roughly 700 steps).
        self.alpha_value = 1.0 - math.exp(math.log(0.5) / 700.0)
        # The typical size of price's wanderings, also measured slowly.
        self.alpha_disp = 1.0 - math.exp(math.log(0.5) / 1000.0)

        self.value = None
        self.n_obs = 0
        self.sum_px = 0.0
        self.disp_var = None

        # Margin of safety, in units of typical wandering.
        self.buy_z = 2.0       # start buying here
        self.full_buy_z = 4.0  # fully invested by here
        self.sell_z = 2.0      # start selling here
        self.full_sell_z = 3.5 # entirely out by here

        # Never on margin. If the account reports no starting cash,
        # the share limit alone stands in for the size of the account.
        self.cash_known = None

        # Rarely trade: one modest ticket at a time.
        self.lot = max(1, min(self.max_qty, 5))

        self.last_mid = None

    # ------------------------------------------------------------------

    def _price_reading(self, obs):
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if mid is None or not np.isfinite(mid) or mid <= 0:
            if bb and ba and bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            else:
                tp = obs.get("trade_prices") or []
                mid = float(tp[-1]) if tp else self.last_mid
        if mid is None or not np.isfinite(mid) or mid <= 0:
            return None
        return float(mid)

    def _update_value(self, mid, obs):
        # Read the recent trading record as well as the quote, but give it
        # no more weight than one more line in the annual report.
        tp = obs.get("trade_prices") or []
        if tp:
            recent = float(np.median(np.asarray(tp[-20:], dtype=float)))
            px = 0.7 * mid + 0.3 * recent
        else:
            px = mid

        self.n_obs += 1
        if self.n_obs <= self.warmup:
            self.sum_px += px
            self.value = self.sum_px / self.n_obs
        else:
            self.value += self.alpha_value * (px - self.value)

        dev = mid - self.value
        floor_var = (0.004 * self.value) ** 2  # never assume prices sit still
        if self.disp_var is None:
            self.disp_var = max(dev * dev, floor_var)
        else:
            a = 1.0 / self.n_obs if self.n_obs <= self.warmup else self.alpha_disp
            self.disp_var += a * (dev * dev - self.disp_var)
        self.disp_var = max(self.disp_var, floor_var)

    def _round_down(self, p):
        return math.floor(p / self.tick + 1e-9) * self.tick

    def _round_up(self, p):
        return math.ceil(p / self.tick - 1e-9) * self.tick

    # ------------------------------------------------------------------

    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            return []

    def _decide(self, obs):
        mid = self._price_reading(obs)
        if mid is None:
            return []
        self.last_mid = mid

        cash = float(obs.get("cash", 0.0) or 0.0)
        pos = int(obs.get("position", 0) or 0)
        if self.cash_known is None:
            self.cash_known = cash > 0

        self._update_value(mid, obs)

        if self.n_obs < self.warmup:
            return []  # still reading the reports

        sd = math.sqrt(self.disp_var)
        if sd <= 0:
            return []
        z = (mid - self.value) / sd

        bb = obs.get("best_bid") or 0.0
        ba = obs.get("best_ask") or 0.0
        orders = []

        # ---------------- Bargain: buy ----------------
        if z <= -self.buy_z:
            depth = min(1.0, (-z - self.buy_z) / (self.full_buy_z - self.buy_z))
            target = int(round(self.max_pos * (0.3 + 0.7 * depth)))
            target = min(target, self.max_pos)
            want = target - pos
            if want > 0:
                # The most I'll pay is still well under value.
                max_price = self.value - self.buy_z * sd
                if ba and ba > 0 and ba <= max_price:
                    price = self._round_down(ba)  # cheap enough to take
                else:
                    price = self._round_down(min(max_price, bb + self.tick if bb > 0 else max_price))
                if price > 0:
                    qty = min(want, self.lot)
                    if self.cash_known:
                        affordable = int(math.floor(max(cash, 0.0) / price))
                        qty = min(qty, affordable)
                    if qty > 0:
                        orders.append({"side": "buy", "type": "limit",
                                       "price": round(price, 2), "qty": int(qty)})

        # ---------------- Dear: sell what I own ----------------
        elif z >= self.sell_z and pos > 0:
            richness = min(1.0, (z - self.sell_z) / (self.full_sell_z - self.sell_z))
            keep = int(round(pos * (1.0 - richness) * 0.5)) if richness < 1.0 else 0
            # Keep at most half once it is clearly dear, nothing once it is absurd.
            keep = min(keep, pos)
            give = pos - keep
            if give > 0:
                min_price = self.value + self.sell_z * sd
                if bb and bb > 0 and bb >= min_price:
                    price = self._round_up(bb)  # rich enough to hit the bid
                else:
                    price = self._round_up(max(min_price, ba - self.tick if ba > 0 else min_price))
                qty = min(give, self.lot)
                if qty > 0 and price > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(price, 2), "qty": int(qty)})

        # ---------------- Safety: never short ----------------
        if pos < 0:
            orders = [{"side": "buy", "type": "limit",
                       "price": round(self._round_up(ba if ba > 0 else mid), 2),
                       "qty": int(min(-pos, self.max_qty))}]

        return orders[: self.max_orders]
