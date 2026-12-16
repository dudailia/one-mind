import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = params.get("tick_size", 0.01)
        self.max_pos = params.get("max_position", 100)
        self.max_qty = params.get("max_order_qty", 10)
        self.max_orders = params.get("max_orders_per_tick", 10)
        self.mids = []
        self.entry_price = None
        self.entry_step = None
        self.peak = None  # best favorable price since entry
        self.direction = 0
        self.cooldown_until = -1

    def _r(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        orders = []
        step = obs["step"]
        mid = obs["mid"]
        pos = obs["position"]
        bb = obs["best_bid"]
        ba = obs["best_ask"]
        spread = obs["spread"]

        if mid is None or (isinstance(mid, float) and math.isnan(mid)):
            return orders
        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-200:]

        m = self.mids
        n = len(m)
        if n < 12:
            return orders

        arr = np.array(m)
        # momentum measures
        fast = mid - m[-4]
        slow = mid - m[-11]
        rets = np.diff(arr[-21:]) if n >= 21 else np.diff(arr)
        vol = float(np.std(rets)) if len(rets) > 2 else self.tick
        vol = max(vol, self.tick * 0.5)

        # trade flow
        tv = obs.get("trade_volumes") or []
        flow = 0.0
        if tv:
            recent = tv[-15:]
            tot = sum(abs(x) for x in recent)
            flow = (sum(recent) / tot) if tot > 0 else 0.0

        # book imbalance
        bq = sum(q for _, q in obs["bids"][:3])
        aq = sum(q for _, q in obs["asks"][:3])
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        # score: momentum normalized by vol, confirmed by flow
        z = slow / (vol * math.sqrt(10))
        score = 0.0
        if fast * slow > 0:
            score = z
        score += 0.8 * flow + 0.4 * imb

        remaining_budget = self.max_orders

        def send(side, qty, typ="market", price=None):
            nonlocal remaining_budget
            qty = int(min(qty, self.max_qty))
            if qty <= 0 or remaining_budget <= 0:
                return
            o = {"side": side, "type": typ, "qty": qty}
            if typ == "limit":
                o["price"] = self._r(price)
            orders.append(o)
            remaining_budget -= 1

        # ---- exits first: get out before the crowd turns ----
        if pos != 0:
            sgn = 1 if pos > 0 else -1
            if self.entry_price is None:
                self.entry_price = mid
                self.entry_step = step
                self.peak = mid
                self.direction = sgn
            if sgn > 0:
                self.peak = max(self.peak, mid)
                giveback = self.peak - mid
                pnl = mid - self.entry_price
            else:
                self.peak = min(self.peak, mid)
                giveback = mid - self.peak
                pnl = self.entry_price - mid

            held = step - (self.entry_step if self.entry_step is not None else step)
            stop = max(3 * vol, 3 * self.tick)
            trail = max(2 * vol, 2 * self.tick)
            exit_now = False
            if pnl < -stop:
                exit_now = True
            elif giveback > trail and (self.peak - self.entry_price) * sgn > trail:
                exit_now = True
            elif flow * sgn < -0.4 and fast * sgn < 0:
                exit_now = True
            elif held > 40 and pnl <= 0:
                exit_now = True

            if exit_now:
                side = "sell" if pos > 0 else "buy"
                left = abs(pos)
                while left > 0 and remaining_budget > 0:
                    q = min(left, self.max_qty)
                    send(side, q)
                    left -= q
                self.cooldown_until = step + 5
                self.entry_price = None
                self.peak = None
                return orders

        if step < self.cooldown_until:
            return orders

        # ---- entries: chase the surge, size up as it runs ----
        threshold = 1.2
        if abs(score) > threshold and spread <= max(4 * self.tick, 3 * vol):
            sgn = 1 if score > 0 else -1
            # don't enter against existing position
            if pos * sgn >= 0:
                strength = abs(score)
                if strength > 3:
                    per = 10
                    k = 4
                elif strength > 2:
                    per = 10
                    k = 2
                else:
                    per = 5
                    k = 1
                room = self.max_pos - abs(pos)
                side = "buy" if sgn > 0 else "sell"
                total = min(room, per * k)
                while total > 0 and remaining_budget > 0:
                    q = min(total, self.max_qty, per)
                    send(side, q)
                    total -= q
                if pos == 0 and orders:
                    self.entry_price = ba if sgn > 0 else bb
                    self.entry_step = step
                    self.peak = mid
                    self.direction = sgn
                elif orders and self.entry_price is not None:
                    # blend entry price roughly
                    self.entry_price = 0.5 * self.entry_price + 0.5 * mid
        else:
            # momentum faded and flat-ish: reduce residual position gradually
            if pos != 0 and abs(score) < 0.3:
                side = "sell" if pos > 0 else "buy"
                send(side, min(abs(pos), self.max_qty))
                if abs(pos) <= self.max_qty:
                    self.entry_price = None
                    self.peak = None

        return orders
