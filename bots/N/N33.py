import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01) or 0.01)
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = max(1, int(params.get("max_order_qty", 10)))
        self.max_orders = max(1, int(params.get("max_orders_per_tick", 10)))
        try:
            self.dec = max(0, int(round(-math.log10(self.tick)))) + 1
        except Exception:
            self.dec = 3

        # Online statistics
        self.prev_mid = None
        self.var = None          # EWMA variance of mid changes
        self.mom = 0.0           # EWMA of mid changes (short-term drift)
        self.spread_avg = None

        # Adaptive edge (extra half-width in ticks), hill-climbed on PnL
        self.edge = 1
        self.edge_dir = 1
        self.edge_min = 0
        self.edge_max = 4
        self.period = 300
        self.period_start_eq = None
        self.prev_perf = None

    # ------------------------------------------------------------------ helpers
    def _floor(self, p):
        t = self.tick
        return round(math.floor(p / t + 1e-9) * t, self.dec)

    def _ceil(self, p):
        t = self.tick
        return round(math.ceil(p / t - 1e-9) * t, self.dec)

    def _rnd(self, p):
        t = self.tick
        return round(round(p / t) * t, self.dec)

    @staticmethod
    def _f(x, default=None):
        try:
            v = float(x)
            if math.isnan(v) or math.isinf(v):
                return default
            return v
        except Exception:
            return default

    # ---------------------------------------------------------------- main loop
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        t = self.tick
        step = int(obs.get("step", 0) or 0)
        pos = int(obs.get("position", 0) or 0)
        cash = self._f(obs.get("cash", 0.0), 0.0)

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = self._f(obs.get("best_bid"))
        ba = self._f(obs.get("best_ask"))
        mid = self._f(obs.get("mid"))

        if bb is None and bids:
            bb = self._f(bids[0][0])
        if ba is None and asks:
            ba = self._f(asks[0][0])
        if mid is None:
            if bb is not None and ba is not None:
                mid = 0.5 * (bb + ba)
            else:
                return []
        if bb is None or bb <= 0:
            bb = mid - t
        if ba is None or ba <= 0:
            ba = mid + t
        if ba <= bb:
            ba = bb + t
        if mid <= 0:
            return []

        spread = max(t, ba - bb)
        s_ticks = int(round(spread / t))

        # ---------------------------------------------------- update statistics
        if self.prev_mid is not None:
            dm = mid - self.prev_mid
            if self.var is None:
                self.var = max(dm * dm, (0.5 * t) ** 2)
            else:
                self.var = 0.97 * self.var + 0.03 * dm * dm
            self.mom = 0.85 * self.mom + 0.15 * dm
        self.prev_mid = mid
        sigma = math.sqrt(self.var) if self.var is not None else t
        sigma = max(sigma, 0.5 * t)
        self.spread_avg = spread if self.spread_avg is None else 0.95 * self.spread_avg + 0.05 * spread

        # ------------------------------------------- adaptive edge hill-climbing
        equity = cash + pos * mid
        if self.period_start_eq is None:
            self.period_start_eq = equity
        elif step > 0 and step % self.period == 0:
            perf = equity - self.period_start_eq
            if self.prev_perf is not None and perf < self.prev_perf:
                self.edge_dir = -self.edge_dir
            self.edge += self.edge_dir
            if self.edge > self.edge_max:
                self.edge = self.edge_max
                self.edge_dir = -1
            if self.edge < self.edge_min:
                self.edge = self.edge_min
                self.edge_dir = 1
            self.prev_perf = perf
            self.period_start_eq = equity

        # ------------------------------------------------------ fair value
        # L1 microprice
        bq1 = self._f(bids[0][1], 0.0) if bids else 0.0
        aq1 = self._f(asks[0][1], 0.0) if asks else 0.0
        if bq1 + aq1 > 0:
            micro = (bb * aq1 + ba * bq1) / (bq1 + aq1)
        else:
            micro = mid

        # Deeper book imbalance (weighted top levels)
        wb = 0.0
        wa = 0.0
        for i, lvl in enumerate(bids[:5]):
            wb += self._f(lvl[1], 0.0) * (0.6 ** i)
        for i, lvl in enumerate(asks[:5]):
            wa += self._f(lvl[1], 0.0) * (0.6 ** i)
        deep_imb = (wb - wa) / (wb + wa) if (wb + wa) > 0 else 0.0

        # Trade flow imbalance (recent signed volume)
        tv = obs.get("trade_volumes") or []
        flow = 0.0
        if tv:
            recent = tv[-15:]
            num = 0.0
            den = 0.0
            n = len(recent)
            for i, v in enumerate(recent):
                v = self._f(v, 0.0)
                w = 0.85 ** (n - 1 - i)
                num += w * v
                den += w * abs(v)
            if den > 0:
                flow = num / den

        fair = (micro
                + 0.25 * deep_imb * spread
                + 0.30 * flow * max(sigma, 0.5 * spread)
                + 0.5 * self.mom)

        # ------------------------------------------------ inventory skew
        q = pos / float(self.max_pos) if self.max_pos > 0 else 0.0
        skew_scale = 0.5 * spread + 2.0 * t + 2.0 * sigma
        res = fair - q * skew_scale

        # half-width
        h = max(0.5 * t, 0.25 * spread, 0.6 * sigma) + self.edge * t

        orders = []
        buy_cap = max(0, self.max_pos - pos)
        sell_cap = max(0, self.max_pos + pos)

        # ------------------------------------------- risk: emergency flatten
        if abs(pos) >= int(0.9 * self.max_pos):
            qty = min(self.max_qty, abs(pos) - int(0.7 * self.max_pos))
            if qty > 0:
                if pos > 0 and res < bb + 0.5 * spread:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._rnd(bb), "qty": int(qty)})
                    sell_cap -= qty
                elif pos < 0 and res > ba - 0.5 * spread:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._rnd(ba), "qty": int(qty)})
                    buy_cap -= qty

        # ------------------------------------------- opportunistic taking
        take_thr = max(t, 1.2 * sigma) + 0.5 * self.edge * t
        if not orders:
            if res - ba > take_thr and buy_cap > 0:
                qty = min(self.max_qty, buy_cap, max(1, int(aq1) if aq1 > 0 else self.max_qty))
                orders.append({"side": "buy", "type": "limit",
                               "price": self._rnd(ba), "qty": int(qty)})
                buy_cap -= qty
            elif bb - res > take_thr and sell_cap > 0:
                qty = min(self.max_qty, sell_cap, max(1, int(bq1) if bq1 > 0 else self.max_qty))
                orders.append({"side": "sell", "type": "limit",
                               "price": self._rnd(bb), "qty": int(qty)})
                sell_cap -= qty

        # ------------------------------------------------ passive quotes
        bid_px = self._floor(res - h)
        ask_px = self._ceil(res + h)

        # Never cross; at most one tick inside the current touch
        inner_bid = bb + t if s_ticks >= 2 else bb
        inner_ask = ba - t if s_ticks >= 2 else ba
        bid_px = min(bid_px, self._rnd(inner_bid), self._rnd(ba - t))
        ask_px = max(ask_px, self._rnd(inner_ask), self._rnd(bb + t))
        if ask_px <= bid_px:
            ask_px = self._rnd(bid_px + t)

        # Sizes skewed by inventory
        bid_qty = int(round(self.max_qty * min(1.0, max(0.0, 1.0 - q))))
        ask_qty = int(round(self.max_qty * min(1.0, max(0.0, 1.0 + q))))

        # Pull side facing strong adverse momentum
        if self.mom > 1.5 * sigma and q > -0.5:
            ask_qty = ask_qty // 2
        if self.mom < -1.5 * sigma and q < 0.5:
            bid_qty = bid_qty // 2

        layer_gap = max(1, min(3, s_ticks)) * t

        def add(side, price, qty):
            if len(orders) >= self.max_orders or qty <= 0 or price <= 0:
                return 0
            qty = int(min(qty, self.max_qty))
            orders.append({"side": side, "type": "limit",
                           "price": self._rnd(price), "qty": qty})
            return qty

        # Level 1
        if buy_cap > 0:
            buy_cap -= add("buy", bid_px, min(bid_qty, buy_cap))
        if sell_cap > 0:
            sell_cap -= add("sell", ask_px, min(ask_qty, sell_cap))

        # Deeper layers to capture larger swings
        for k in range(1, 3):
            if buy_cap > 0:
                px = bid_px - k * layer_gap - (k - 1) * t
                buy_cap -= add("buy", px, min(max(1, bid_qty), buy_cap))
            if sell_cap > 0:
                px = ask_px + k * layer_gap + (k - 1) * t
                sell_cap -= add("sell", px, min(max(1, ask_qty), sell_cap))

        return orders[: self.max_orders]
