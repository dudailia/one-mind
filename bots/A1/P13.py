import math
import numpy as np


class Strategy:
    """
    The 1994 Moscow OTC speculator.

    Market view: there are no fundamentals worth trusting, information is
    rumor, liquidity comes and goes, and prices move in violent waves.
    Money is made by jumping on a rally early, adding while the crowd keeps
    piling in, and selling into the euphoria before it turns. When the
    crowd panics, you either get out fast or, if you are already flat,
    leave cheap bids far below the market for desperate sellers.

    Mostly long-biased, the way that market was. Shorting is used only
    briefly and in small size during an obvious crash. Quotes are wide,
    like a street dealer's. Losers are cut without sentiment.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.hist_len = 300

        self.entry = None
        self.peak = None
        self.trough = None
        self.cooldown = 0
        self.last_pos = 0
        self.max_short = min(25, self.max_pos)

    # ------------------------------------------------------------ helpers
    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _chunks(self, side, qty, otype="market", price=None, budget=None):
        orders = []
        qty = int(qty)
        if budget is None:
            budget = self.max_orders
        while qty > 0 and len(orders) < budget:
            q = min(self.max_qty, qty)
            o = {"side": side, "type": otype, "qty": int(q)}
            if otype == "limit":
                o["price"] = float(price)
            orders.append(o)
            qty -= q
        return orders

    @staticmethod
    def _f(x, default):
        try:
            x = float(x)
            if math.isfinite(x):
                return x
        except Exception:
            pass
        return default

    # ------------------------------------------------------------ main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        pos = int(obs.get("position", 0) or 0)
        best_bid = self._f(obs.get("best_bid"), float("nan"))
        best_ask = self._f(obs.get("best_ask"), float("nan"))
        mid = self._f(obs.get("mid"), float("nan"))

        if not math.isfinite(mid) or mid <= 0:
            if math.isfinite(best_bid) and math.isfinite(best_ask) and best_bid > 0 and best_ask > 0:
                mid = 0.5 * (best_bid + best_ask)
            elif self.mids:
                mid = self.mids[-1]
            else:
                return []
        if not math.isfinite(best_bid) or best_bid <= 0:
            best_bid = mid - self.tick
        if not math.isfinite(best_ask) or best_ask <= 0:
            best_ask = mid + self.tick
        spread = max(best_ask - best_bid, self.tick)

        self.mids.append(mid)
        if len(self.mids) > self.hist_len:
            self.mids = self.mids[-self.hist_len:]

        # Track position changes so entry, peak, and trough stay sensible.
        if pos != self.last_pos:
            if pos == 0:
                self.entry = None
                self.peak = None
                self.trough = None
            elif self.last_pos == 0 or (pos > 0) != (self.last_pos > 0):
                self.entry = mid
                self.peak = mid
                self.trough = mid
            elif abs(pos) > abs(self.last_pos) and self.entry is not None:
                added = abs(pos) - abs(self.last_pos)
                self.entry = (self.entry * abs(self.last_pos) + mid * added) / abs(pos)
        self.last_pos = pos
        if self.cooldown > 0:
            self.cooldown -= 1

        n = len(self.mids)
        if n < 12:
            return []

        # Read the street: how hot is the market, and which way is the crowd running?
        arr = np.asarray(self.mids[-60:], dtype=float)
        rets = np.diff(np.log(arr))
        vol = float(np.std(rets)) if len(rets) > 2 else 0.0
        vol = max(vol, 0.5 * self.tick / mid, 1e-4)

        lb = min(10, n - 1)
        mom = math.log(mid / self.mids[-1 - lb]) / (vol * math.sqrt(lb))
        lb2 = min(30, n - 1)
        mom_long = math.log(mid / self.mids[-1 - lb2]) / (vol * math.sqrt(lb2))

        vols = obs.get("trade_volumes") or []
        recent = [self._f(v, 0.0) for v in vols[-20:]]
        tot = sum(abs(v) for v in recent)
        flow = (sum(recent) / tot) if tot > 0 else 0.0

        # Order book lean, as a rough sense of who is waiting where.
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = sum(self._f(q, 0.0) for _, q in bids[:3]) if bids else 0.0
        aq = sum(self._f(q, 0.0) for _, q in asks[:3]) if asks else 0.0
        book = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        signal = 0.55 * mom + 0.25 * mom_long + 0.9 * flow + 0.3 * book

        orders = []
        budget = self.max_orders

        # ================= LONG: ride the wave, sell the euphoria =================
        if pos > 0:
            self.peak = max(self.peak or mid, mid)
            stop_dist = max(3.0 * vol * math.sqrt(10), 2.5 * spread / mid)
            dd_from_peak = (self.peak - mid) / self.peak
            gain = (mid - self.entry) / self.entry if self.entry else 0.0

            # Panic or trailing stop: dump everything at market, no arguing.
            if dd_from_peak > stop_dist or signal < -0.9 or gain < -1.5 * stop_dist:
                orders += self._chunks("sell", pos, "market", budget=budget)
                self.cooldown = 8
                return orders

            # Euphoria: big gain plus a stalling crowd means selling half into the buyers.
            tp = 6.0 * vol * math.sqrt(20)
            if gain > tp and (flow < 0.2 or mom < 0.5):
                q = max(1, pos // 2)
                orders += self._chunks("sell", q, "market", budget=budget)
                budget -= len(orders)
            else:
                # Keep a greedy offer above the market for any buyer who overpays.
                ask_px = self._rt(max(best_ask, mid * (1 + 2.5 * vol)) + spread)
                q = min(self.max_qty, max(1, pos // 4))
                if budget > 0:
                    orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": int(q)})
                    budget -= 1

            # Pyramiding: if already making money and the crowd is still running, add.
            if gain > 0.5 * stop_dist and signal > 1.4 and flow > 0.25 and pos < self.max_pos and budget > 0:
                add = min(20, self.max_pos - pos)
                o = self._chunks("buy", add, "market", budget=min(2, budget))
                orders += o
                budget -= len(o)
            return orders

        # ================= SHORT: brief and small, crash only =================
        if pos < 0:
            self.trough = min(self.trough or mid, mid)
            stop_dist = max(2.5 * vol * math.sqrt(10), 2.5 * spread / mid)
            up_from_trough = (mid - self.trough) / self.trough
            if up_from_trough > stop_dist or signal > 0.3:
                orders += self._chunks("buy", -pos, "market", budget=budget)
                self.cooldown = 8
                return orders
            gain = (self.entry - mid) / self.entry if self.entry else 0.0
            if gain > 5.0 * vol * math.sqrt(20):
                orders += self._chunks("buy", -pos, "market", budget=budget)
                self.cooldown = 5
                return orders
            # Leave a lowball bid to cover into the panic.
            bid_px = self._rt(min(best_bid, mid * (1 - 2.0 * vol)) - spread)
            if bid_px > 0:
                orders.append({"side": "buy", "type": "limit", "price": bid_px,
                               "qty": int(min(self.max_qty, -pos))})
            return orders

        # ================= FLAT: wait for the rumor, or fish the panic =================
        if self.cooldown > 0:
            return orders

        # A rally starts and the crowd is buying, so jump in hard at market.
        if signal > 1.3 and flow > 0.2 and mom > 0.8:
            size = int(min(self.max_pos, 30 + 15 * (signal - 1.3)))
            size = max(10, min(size, 60))
            orders += self._chunks("buy", size, "market", budget=budget)
            return orders

        # Obvious crash: take a small, quick short.
        if signal < -1.9 and flow < -0.45 and mom < -1.2:
            orders += self._chunks("sell", self.max_short, "market", budget=budget)
            return orders

        # Panic without full collapse: leave cheap bids deep below for desperate sellers.
        if signal < -1.0:
            for k, depth in enumerate((3.0, 5.0, 8.0)):
                px = self._rt(min(best_bid, mid * (1 - depth * vol)) - k * spread)
                if px > 0 and budget > 0:
                    orders.append({"side": "buy", "type": "limit", "price": px, "qty": 5})
                    budget -= 1
            return orders

        # Quiet market: work the street wide, with a lowball bid and a fat offer, small size.
        half = max(1.5 * spread, mid * 2.0 * vol)
        bid_px = self._rt(mid - half)
        ask_px = self._rt(mid + half)
        if bid_px > 0 and bid_px < best_ask:
            orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": 3})
        if ask_px > best_bid:
            orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": 3})
        return orders
