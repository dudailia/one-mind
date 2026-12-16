import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = params.get("tick_size", 0.01)
        self.max_pos = params.get("max_position", 100)
        self.max_qty = params.get("max_order_qty", 10)
        self.max_orders = params.get("max_orders_per_tick", 10)
        self.mids = []
        self.entry_avg = None

    def _r(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        orders = []
        mid = obs["mid"]
        pos = obs["position"]
        bb = obs["best_bid"]
        ba = obs["best_ask"]
        spread = obs["spread"]
        if mid is None or (isinstance(mid, float) and math.isnan(mid)):
            return []
        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-200:]
        m = np.array(self.mids)
        n = len(m)

        slow = float(np.mean(m[-40:])) if n >= 5 else mid
        fast = float(np.mean(m[-5:])) if n >= 3 else mid
        sd = float(np.std(m[-40:])) if n >= 10 else self.tick * 3
        sd = max(sd, self.tick)
        z = (mid - slow) / sd

        # order flow imbalance from recent trades
        vols = obs.get("trade_volumes") or []
        flow = float(np.sum(vols[-15:])) if len(vols) else 0.0

        # book imbalance
        bq = sum(q for _, q in obs["bids"][:3]) if obs["bids"] else 0
        aq = sum(q for _, q in obs["asks"][:3]) if obs["asks"] else 0
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        # momentum of the excitement
        mom = fast - slow

        room_buy = self.max_pos - pos
        room_sell = self.max_pos + pos

        # Sell into excitement: price stretched up, buyers aggressive
        excited = z > 1.2 or (z > 0.8 and flow > 0 and imb > 0.3)
        # Buy quietly into weakness
        weak = z < -0.5 or (flow < 0 and z < 0)

        def add(side, typ, price, qty):
            qty = int(min(qty, self.max_qty))
            if qty <= 0 or len(orders) >= self.max_orders:
                return
            o = {"side": side, "type": typ, "qty": qty}
            if typ == "limit":
                o["price"] = self._r(price)
            orders.append(o)

        if excited and pos > -20:
            # distribute inventory: offer passively at ask, scale up when long
            qty_total = min(room_sell, 10 + (10 if pos > 30 else 0))
            if z > 2.0 and pos > 0:
                add("sell", "market", None, min(10, pos, room_sell))
                qty_total -= 10
            p = ba
            for k in range(3):
                if qty_total <= 0:
                    break
                q = min(5, qty_total)
                add("sell", "limit", p + k * self.tick, q)
                qty_total -= q
        elif weak or pos < 40:
            # patient accumulation: stack bids at and below best bid
            base = 10 if weak else 5
            if pos > 70:
                base = 0
            qty_total = min(room_buy, base * 2)
            # stay passive, never cross
            p = bb if spread >= 2 * self.tick else bb
            if z < -1.5 and mom > 0 and room_buy > 0:
                # capitulation easing: lift a small clip
                add("buy", "market", None, min(5, room_buy))
                qty_total -= 5
            for k in range(4):
                if qty_total <= 0:
                    break
                q = min(5, qty_total)
                add("buy", "limit", p - k * self.tick, q)
                qty_total -= q

        # inventory risk control: trim when large and price turning down
        if pos > 80 and mom < 0:
            add("sell", "market", None, min(10, pos))
        if pos < -50 and mom > 0:
            add("buy", "market", None, min(10, -pos))

        # mean-reversion exit for shorts picked up in the excitement
        if pos < 0 and z < 0:
            add("buy", "limit", bb + (self.tick if spread > 2 * self.tick else 0), min(10, -pos))

        return orders[: self.max_orders]
