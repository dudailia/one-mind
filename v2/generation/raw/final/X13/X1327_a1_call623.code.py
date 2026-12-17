# Strategy: Tick-rule/aggressor divergence trader that isolates "against-the-tick" prints (buyer-initiated trades printing on downticks, seller-initiated trades printing on upticks, read as hidden accumulation/distribution), accumulates their size in a ~12-step decaying memory normalised by its own variability, and steers inventory toward a tanh target with small market orders plus a passive touch quote on the target side.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_prices = []
        self.prev_vols = []
        self.last_trade_price = None
        self.last_tick_dir = 0
        hl = 12.0
        self.alpha = 1.0 - math.exp(-math.log(2.0) / hl)
        self.mem = 0.0
        self.var = 1e-6
        self.var_alpha = 1.0 / 150.0
        self.sig = 0.0
        self.n = 0

    def _new_trades(self, prices, vols):
        pp, pv = self.prev_prices, self.prev_vols
        L = len(pp)
        if L == 0:
            return list(zip(prices, vols))
        cur = list(zip(prices, vols))
        prev = list(zip(pp, pv))
        for s in range(0, L + 1):
            m = L - s
            if m > len(cur):
                continue
            if prev[s:] == cur[:m]:
                return cur[m:]
        return cur

    def on_tick(self, obs: dict) -> list:
        prices = list(obs.get("trade_prices", []) or [])
        vols = list(obs.get("trade_vols", obs.get("trade_volumes", [])) or [])
        n = min(len(prices), len(vols))
        prices = [float(p) for p in prices[-n:]] if n else []
        vols = [float(v) for v in vols[-n:]] if n else []

        new = self._new_trades(prices, vols)
        self.prev_prices = prices
        self.prev_vols = vols

        # Against-the-tick flow
        x = 0.0
        for p, v in new:
            if self.last_trade_price is not None:
                if p > self.last_trade_price + 1e-9:
                    d = 1
                elif p < self.last_trade_price - 1e-9:
                    d = -1
                else:
                    d = self.last_tick_dir
            else:
                d = 0
            s = 1 if v > 0 else (-1 if v < 0 else 0)
            if d != 0 and s != 0 and d == -s:
                x += s * abs(v)
            self.last_trade_price = p
            if d != 0:
                self.last_tick_dir = d

        self.mem = (1.0 - self.alpha) * self.mem + self.alpha * x
        self.var = (1.0 - self.var_alpha) * self.var + self.var_alpha * self.mem * self.mem
        self.n += 1
        z = self.mem / math.sqrt(self.var + 1e-12)
        if self.n < 15:
            z *= self.n / 15.0
        self.sig = 0.7 * self.sig + 0.3 * z

        pos = int(obs.get("position", 0))
        target = int(round(self.max_pos * 0.85 * math.tanh(0.8 * self.sig)))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        orders = []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if abs(diff) >= 1:
            q = min(self.max_qty, max(1, int(math.ceil(abs(diff) * 0.35))))
            q = min(q, abs(diff))
            side = "buy" if diff > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": int(q)})
            rem = abs(diff) - q
            if rem > 0 and bb is not None and ba is not None and bb > 0 and ba > 0:
                pq = min(self.max_qty, max(1, rem // 2))
                if side == "buy":
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(float(bb), 2), "qty": int(pq)})
                else:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(float(ba), 2), "qty": int(pq)})
        else:
            # keep a small passive presence on the signal side to stay active
            if bb is not None and ba is not None and bb > 0 and ba > 0:
                if self.sig >= 0 and pos < self.max_pos:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(float(bb), 2), "qty": 2})
                elif self.sig < 0 and pos > -self.max_pos:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(float(ba), 2), "qty": 2})

        return orders[: self.max_orders]
