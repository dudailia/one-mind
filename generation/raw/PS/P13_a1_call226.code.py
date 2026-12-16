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
        self.last_entry_step = -100
        self.cooldown = 3
        self.max_hold = 8
        self.take_profit = 3.0   # in units of vol
        self.stop_loss = 4.0

    def _vol(self):
        m = self.mids
        if len(m) < 6:
            return None
        arr = np.array(m[-30:])
        d = np.diff(arr)
        if len(d) < 3:
            return None
        s = float(np.std(d))
        return max(s, self.tick * 0.5)

    def _orders(self, side, qty, mkt=True, price=None):
        out = []
        remaining = int(qty)
        while remaining > 0 and len(out) < self.max_orders:
            q = min(self.max_qty, remaining)
            o = {"side": side, "type": "market" if mkt else "limit", "qty": int(q)}
            if not mkt:
                o["price"] = round(price, 2)
            out.append(o)
            remaining -= q
        return out

    def on_tick(self, obs: dict) -> list[dict]:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        step = obs["step"]
        mid = obs["mid"]
        if mid is None or not (mid > 0) or math.isnan(mid):
            return []
        self.mids.append(mid)
        pos = obs["position"]
        vol = self._vol()
        if vol is None:
            return []

        m = self.mids
        # sharp move detection: last 3 steps displacement vs vol
        k = 3
        move = m[-1] - m[-1 - k] if len(m) > k else 0.0
        z = move / (vol * math.sqrt(k))

        # order-flow confirmation: signed volume of recent trades
        tv = obs.get("trade_volumes", [])
        flow = float(sum(tv[-8:])) if tv else 0.0
        tot = float(sum(abs(x) for x in tv[-8:])) if tv else 0.0
        imb = flow / tot if tot > 0 else 0.0

        # book imbalance: someone loading one side
        bq = sum(q for _, q in obs["bids"][:3]) if obs["bids"] else 0
        aq = sum(q for _, q in obs["asks"][:3]) if obs["asks"] else 0
        bimb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        orders = []

        # exit logic: grab profits fast, cut dead trades
        if pos != 0 and self.entry_price is not None:
            pnl_move = (mid - self.entry_price) * (1 if pos > 0 else -1)
            held = step - (self.entry_step if self.entry_step is not None else step)
            exit_now = False
            if pnl_move >= self.take_profit * vol:
                exit_now = True
            elif pnl_move <= -self.stop_loss * vol:
                exit_now = True
            elif held >= self.max_hold:
                exit_now = True
            # momentum reversal against us
            elif (pos > 0 and z < -1.2) or (pos < 0 and z > 1.2):
                exit_now = True
            if exit_now:
                side = "sell" if pos > 0 else "buy"
                orders += self._orders(side, min(abs(pos), self.max_qty * self.max_orders))
                if abs(pos) <= self.max_qty * self.max_orders:
                    self.entry_price = None
                    self.entry_step = None
                return orders[: self.max_orders]

        if pos == 0:
            self.entry_price = None
            self.entry_step = None

        # entry: join sharp moves immediately, big size, reckless
        if step - self.last_entry_step >= self.cooldown:
            direction = 0
            strength = abs(z)
            if z > 1.8 and (imb > 0.1 or bimb > 0.1):
                direction = 1
            elif z < -1.8 and (imb < -0.1 or bimb < -0.1):
                direction = -1
            if direction != 0:
                room = self.max_pos - direction * pos
                if room > 0:
                    size = int(min(room, self.max_qty * (2 if strength > 2.5 else 1)))
                    if size > 0:
                        side = "buy" if direction > 0 else "sell"
                        orders += self._orders(side, size)
                        new_pos = pos + direction * size
                        if pos == 0 or self.entry_price is None:
                            self.entry_price = mid
                            self.entry_step = step
                        else:
                            w = abs(pos) / (abs(pos) + size)
                            self.entry_price = self.entry_price * w + mid * (1 - w)
                        self.last_entry_step = step

        return orders[: self.max_orders]
