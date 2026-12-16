import math
import numpy as np


class Strategy:
    """
    The Porch-Swing Ledger.

    A 1970s small-town value investor working by telephone. Every "quarter"
    (a fixed block of steps) the trader closes the books and writes down what
    the business typically changed hands for. Intrinsic value is the median of
    those quarterly ledger entries, blended with a very slow average. The trader
    distrusts any single day's quote.

    The trader only picks up the phone when the crowd has pushed the price far
    from that value, measured against how far it usually wanders. They buy in
    tranches, adding only as the bargain deepens. They sell in thirds when the
    crowd becomes euphoric. They never short and never borrow. Everything in
    between is ignored.

    "Most days the market offers me nothing, and I take it."
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_n = int(params.get("max_orders_per_tick", 10))

        # The ledger: quarterly typical prices
        self.quarter_len = 40
        self.quarters = []
        self.cur_quarter = []
        self.min_quarters = 3
        self.ema = None
        self.ema_alpha = 1.0 / 400.0

        # How far price usually strays from value (log deviations)
        self.devs = []
        self.dev_cap = 600
        self.recent_devs = []

        # Margin-of-safety ladder: each rung earns one tranche
        self.entry_z = [2.0, 2.7, 3.4, 4.2]
        self.tranche = self.max_pos / float(len(self.entry_z))

        # Selling ladder: fraction of peak holdings still kept after each rung
        self.sell_z = [1.8, 2.6, 3.4]
        self.keep_frac = [2.0 / 3.0, 1.0 / 3.0, 0.0]

        self.peak_holding = 0
        self.max_orders_per_call = 2  # a patient man on a slow phone line
        self.last_mid = None

    # ---------- helpers ----------
    def _round_down(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, 2)

    def _round_up(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, 2)

    def _valid(self, x):
        try:
            x = float(x)
        except Exception:
            return False
        return math.isfinite(x) and x > 0

    def _split(self, side, qty, price):
        orders = []
        n = 0
        while qty > 0 and n < min(self.max_orders_per_call, self.max_n):
            q = min(qty, self.max_q)
            orders.append({"side": side, "type": "limit", "price": float(price), "qty": int(q)})
            qty -= q
            n += 1
        return orders

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            return []

    def _decide(self, obs):
        mid = obs.get("mid")
        if not self._valid(mid):
            tp = obs.get("trade_prices") or []
            mid = tp[-1] if tp and self._valid(tp[-1]) else self.last_mid
        if not self._valid(mid):
            return []
        mid = float(mid)
        self.last_mid = mid

        # --- keep the books ---
        self.cur_quarter.append(mid)
        self.ema = mid if self.ema is None else self.ema + self.ema_alpha * (mid - self.ema)
        if len(self.cur_quarter) >= self.quarter_len:
            self.quarters.append(float(np.median(self.cur_quarter)))
            self.cur_quarter = []
            if len(self.quarters) > 12:
                self.quarters = self.quarters[-12:]

        if len(self.quarters) < self.min_quarters:
            return []  # still reading the annual reports

        fv = 0.5 * float(np.median(self.quarters[-8:])) + 0.5 * self.ema
        if fv <= 0:
            return []

        dev = math.log(mid / fv)
        self.devs.append(dev)
        if len(self.devs) > self.dev_cap:
            self.devs = self.devs[-self.dev_cap:]
        self.recent_devs.append(dev)
        if len(self.recent_devs) > 3:
            self.recent_devs = self.recent_devs[-3:]

        d = np.asarray(self.devs)
        scale = 1.4826 * float(np.median(np.abs(d - np.median(d))))
        scale = max(scale, 0.004, 4.0 * self.tick / mid)

        z = float(np.mean(self.recent_devs)) / scale  # negative means cheap

        position = int(obs.get("position", 0))
        if position > self.peak_holding:
            self.peak_holding = position
        if position <= 0:
            self.peak_holding = max(position, 0)

        # Never meant to be short. If somehow short, quietly close it.
        if position < 0:
            ask = obs.get("best_ask")
            px = float(ask) if self._valid(ask) else mid
            return self._split("buy", -position, self._round_up(px))

        cheap_zone = -z >= self.entry_z[0]
        rich_zone = z >= self.sell_z[0] and position > 0
        if not (cheap_zone or rich_zone):
            return []  # the market offers nothing today

        # Crowd mood from recent signed flow
        vols = obs.get("trade_volumes") or []
        recent = vols[-20:]
        tot = sum(abs(v) for v in recent)
        mood = (sum(recent) / tot) if tot > 0 else 0.0

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        bid = float(best_bid) if self._valid(best_bid) else mid - self.tick
        ask = float(best_ask) if self._valid(best_ask) else mid + self.tick

        orders = []

        if cheap_zone:
            cheap = -z
            rungs = sum(1 for lvl in self.entry_z if cheap >= lvl)
            target = int(round(self.tranche * rungs))

            # Thesis check: if the ledger itself keeps sliding, buy only half
            if len(self.quarters) >= 4:
                q = self.quarters
                falling = q[-1] < q[-2] < q[-3] < q[-4]
                if falling and q[-1] < q[-4] * (1.0 - 6.0 * scale):
                    target = target // 2

            target = min(target, self.max_pos)
            need = target - position
            if need > 0:
                # Never pay more than the first rung of the margin of safety
                cap = fv * math.exp(-self.entry_z[0] * scale)
                panic = mood < -0.5 and cheap >= self.entry_z[1]
                if cheap >= self.entry_z[-1] or panic:
                    px = min(ask, cap)  # the crowd is dumping; take it
                else:
                    px = min(bid, cap)  # wait at the bid like a gentleman
                px = self._round_down(px)
                if px > 0:
                    orders += self._split("buy", need, px)

        elif rich_zone:
            rich = z
            rungs = sum(1 for lvl in self.sell_z if rich >= lvl)
            peak = max(self.peak_holding, position)
            keep = int(round(peak * self.keep_frac[rungs - 1]))
            sell = position - keep
            if sell > 0:
                floor = fv * math.exp(self.sell_z[0] * scale)
                euphoria = mood > 0.5 and rich >= self.sell_z[1]
                if rich >= self.sell_z[-1] or euphoria:
                    px = max(bid, floor)  # the crowd is paying up; oblige them
                else:
                    px = max(ask, floor)  # offer it and let them come
                px = self._round_up(px)
                orders += self._split("sell", min(sell, position), px)

        return orders[: self.max_n]
