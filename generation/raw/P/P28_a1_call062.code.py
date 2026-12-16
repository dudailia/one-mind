import math
import numpy as np


class Strategy:
    """
    Patient bottom-fisher.

    Leave small buy orders well below a long-run "fair" price and wait.
    If the price never comes down, nothing happens and the money stays put.
    If a buy fills, sell for a modest profit once the price recovers.
    Keep the total holding small, never short, and sell if a loss grows
    too large.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Personal limits, well inside what the exchange allows
        self.my_cap = min(30, self.max_pos)
        self.lot = min(5, self.max_qty)

        # Price memory
        self.mids = []
        self.window = 300
        self.warmup = 60

        # Standing buy price, revised only now and then
        self.buy_price = None
        self.last_reprice = -10**9
        self.reprice_every = 100

        # Cost basis bookkeeping
        self.prev_pos = 0
        self.prev_cash = None
        self.avg_cost = 0.0
        self.first_buy_step = None

        # Waiting periods
        self.cooldown_until = 0
        self.buy_gap = 40
        self.stop_rest = 400

        # Profit and protection settings
        self.take_profit = 0.03
        self.patient_profit = 0.01
        self.patient_after = 1500
        self.stop_loss = 0.10

    # ---------- helpers ----------
    def _round_down(self, p):
        return math.floor(p / self.tick + 1e-9) * self.tick

    def _round_up(self, p):
        return math.ceil(p / self.tick - 1e-9) * self.tick

    def _update_fills(self, pos, cash, step):
        if self.prev_cash is None:
            self.prev_cash = cash
            self.prev_pos = pos
            return
        dpos = pos - self.prev_pos
        dcash = cash - self.prev_cash
        if dpos > 0:
            px = -dcash / dpos if dpos != 0 else 0.0
            if px <= 0:
                px = self.mids[-1] if self.mids else 0.0
            old = max(self.prev_pos, 0)
            if old + dpos > 0:
                self.avg_cost = (self.avg_cost * old + px * dpos) / (old + dpos)
            if self.first_buy_step is None or old == 0:
                self.first_buy_step = step
            # Wait a while before adding more, and add only lower down
            self.cooldown_until = step + self.buy_gap
            if self.buy_price is not None:
                self.buy_price = self._round_down(min(self.buy_price, px) * 0.97)
                self.last_reprice = step
        if pos <= 0:
            self.avg_cost = 0.0
            self.first_buy_step = None
        self.prev_pos = pos
        self.prev_cash = cash

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            step = int(obs.get("step", 0))
            mid = float(obs.get("mid", 0.0))
            best_bid = float(obs.get("best_bid", 0.0) or 0.0)
            best_ask = float(obs.get("best_ask", 0.0) or 0.0)
            pos = int(obs.get("position", 0))
            cash = float(obs.get("cash", 0.0))

            if not (mid > 0) or math.isnan(mid):
                self._update_fills(pos, cash, step)
                return []

            self.mids.append(mid)
            if len(self.mids) > self.window:
                self.mids = self.mids[-self.window:]

            self._update_fills(pos, cash, step)

            orders = []

            # Never meant to be short; if somehow short, quietly buy back
            if pos < 0:
                q = min(-pos, self.max_qty)
                px = self._round_up(best_ask if best_ask > 0 else mid)
                return [{"side": "buy", "type": "limit", "price": px, "qty": q}]

            # ---------- managing what I hold ----------
            if pos > 0 and self.avg_cost > 0:
                # Protection: a loss too big to live with -> get out and rest
                if mid < self.avg_cost * (1.0 - self.stop_loss):
                    remaining = pos
                    while remaining > 0 and len(orders) < self.max_orders:
                        q = min(remaining, self.max_qty)
                        orders.append({"side": "sell", "type": "market", "qty": q})
                        remaining -= q
                    self.cooldown_until = step + self.stop_rest
                    self.buy_price = None
                    return orders

                held = step - (self.first_buy_step if self.first_buy_step is not None else step)
                margin = self.patient_profit if held > self.patient_after else self.take_profit
                target = self._round_up(self.avg_cost * (1.0 + margin))
                # If the market is already above target, sell there instead
                if best_bid > target:
                    target = self._round_down(best_bid)
                remaining = pos
                while remaining > 0 and len(orders) < self.max_orders:
                    q = min(remaining, self.max_qty)
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(target, 2), "qty": q})
                    remaining -= q

            # ---------- waiting low with a small bid ----------
            if len(self.mids) < self.warmup or step < self.cooldown_until:
                return orders
            if pos >= self.my_cap or len(orders) >= self.max_orders:
                return orders

            arr = np.asarray(self.mids, dtype=float)
            ref = float(np.mean(arr))
            rets = np.diff(np.log(arr[-min(len(arr), 200):]))
            vol = float(np.std(rets)) if rets.size > 2 else 0.0
            # Discount: at least 4%, wider when the stock is jumpy
            discount = max(0.04, min(0.15, 3.0 * vol * math.sqrt(50)))

            if self.buy_price is None or step - self.last_reprice >= self.reprice_every:
                new_px = self._round_down(min(ref, mid) * (1.0 - discount))
                if self.buy_price is None or pos == 0:
                    self.buy_price = new_px
                else:
                    self.buy_price = min(self.buy_price, new_px)
                self.last_reprice = step

            if self.buy_price is None or self.buy_price <= 0:
                return orders

            # Don't chase a free-fall: if the price has crashed far below my
            # level, step aside and let it settle.
            if mid < self.buy_price * 0.90:
                return orders

            q = min(self.lot, self.my_cap - pos, self.max_qty)
            if q > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(self.buy_price, 2), "qty": int(q)})
            return orders
        except Exception:
            return []
