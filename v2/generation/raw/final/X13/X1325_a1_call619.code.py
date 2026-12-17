# Strategy: Iceberg-replenishment tracker that detects, at each unchanged best bid/ask, how much of the touch queue was refilled beyond what trade prints consumed (hidden reloading liquidity versus fragile levels that fail under execution), accumulates these execution-conditional refill events per side in a ~12-step decaying memory, and steers inventory toward the side being defended by hidden size with market orders while joining that side's touch passively.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_trades = []
        self.prev_bid = None  # (price_ticks, qty)
        self.prev_ask = None
        self.sb = 0.0
        self.sa = 0.0
        self.decay = math.exp(-math.log(2.0) / 12.0)
        self.var = 0.0
        self.var_alpha = 0.01
        self.n_obs = 0

    def _ticks(self, p):
        return int(round(p / self.tick))

    def _new_trades(self, cur):
        prev = self.prev_trades
        lp = len(prev)
        if lp == 0:
            return cur
        for s in range(lp + 1):
            k = lp - s
            if k > len(cur):
                continue
            if prev[s:] == cur[:k]:
                return cur[k:]
        return cur

    def on_tick(self, obs: dict) -> list:
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        cur = list(zip([float(p) for p in tp], [float(v) for v in tv]))
        new = self._new_trades(cur)
        self.prev_trades = cur

        evt_b = 0.0
        evt_a = 0.0
        cur_bid = (self._ticks(bids[0][0]), float(bids[0][1])) if bids else None
        cur_ask = (self._ticks(asks[0][0]), float(asks[0][1])) if asks else None

        # Bid side: seller-initiated prints against the previous best bid
        if self.prev_bid is not None and cur_bid is not None:
            pb, qb = self.prev_bid
            sold = 0.0
            for p, v in new:
                if v < 0 and self._ticks(p) == pb:
                    sold += -v
            if sold > 0:
                if cur_bid[0] == pb:
                    refill = cur_bid[1] - (qb - sold)
                    r = max(-1.5, min(1.5, refill / sold))
                    evt_b = r * math.sqrt(sold)
                elif cur_bid[0] < pb:
                    evt_b = -math.sqrt(sold)  # support failed under execution

        # Ask side: buyer-initiated prints against the previous best ask
        if self.prev_ask is not None and cur_ask is not None:
            pa, qa = self.prev_ask
            bought = 0.0
            for p, v in new:
                if v > 0 and self._ticks(p) == pa:
                    bought += v
            if bought > 0:
                if cur_ask[0] == pa:
                    refill = cur_ask[1] - (qa - bought)
                    r = max(-1.5, min(1.5, refill / bought))
                    evt_a = r * math.sqrt(bought)
                elif cur_ask[0] > pa:
                    evt_a = -math.sqrt(bought)  # resistance failed

        self.prev_bid = cur_bid
        self.prev_ask = cur_ask

        self.sb = self.decay * self.sb + evt_b
        self.sa = self.decay * self.sa + evt_a
        sig = self.sb - self.sa  # bid defended -> bullish, ask defended -> bearish

        if sig != 0.0 or self.var > 0.0:
            if self.var <= 0.0:
                self.var = sig * sig
            else:
                self.var = (1 - self.var_alpha) * self.var + self.var_alpha * sig * sig
        self.n_obs += 1

        if self.var > 1e-12 and self.n_obs > 15:
            z = sig / math.sqrt(self.var)
        else:
            z = 0.0
        z = max(-4.0, min(4.0, z))

        cap = int(0.9 * self.max_pos)
        target = int(round(cap * math.tanh(z / 1.5)))
        pos = int(obs.get("position", 0))
        diff = target - pos

        orders = []
        mkt_buy = 0
        mkt_sell = 0
        if abs(diff) >= 2:
            q = min(abs(diff), 8, self.max_qty)
            if diff > 0:
                q = min(q, self.max_pos - pos)
                if q > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
                    mkt_buy = q
            else:
                q = min(q, self.max_pos + pos)
                if q > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                    mkt_sell = q

        # Passive participation: join the defended side's touch, lighter on the other side
        if bids and asks:
            bb = float(bids[0][0])
            ba = float(asks[0][0])
            buy_q = 3 if z > 0.3 else (1 if z > -0.5 else 0)
            sell_q = 3 if z < -0.3 else (1 if z < 0.5 else 0)
            if diff >= 1:
                buy_q = max(buy_q, 2)
            if diff <= -1:
                sell_q = max(sell_q, 2)
            room_buy = self.max_pos - pos - mkt_buy
            room_sell = self.max_pos + pos - mkt_sell
            buy_q = min(buy_q, room_buy, self.max_qty)
            sell_q = min(sell_q, room_sell, self.max_qty)
            if buy_q > 0 and len(orders) < self.max_orders:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(bb, 2), "qty": int(buy_q)})
            if sell_q > 0 and len(orders) < self.max_orders:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(ba, 2), "qty": int(sell_q)})

        return orders
