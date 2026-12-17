# Strategy: Execution-conditional iceberg tracker that measures, at each unchanged best bid/ask, how much of the touch queue was refilled beyond what trade prints consumed (hidden reloading liquidity vs. levels that fail under execution), accumulates these refill events per side in a fast ~6-step decaying memory, regresses out any component explained by the mid's slow EMA deviation, and steers inventory toward the side being defended by hidden size using only market orders (no passive quotes, so no contrarian fills).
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
        self.decay = math.exp(-math.log(2.0) / 6.0)
        self.var = 0.0
        self.var_alpha = 0.02
        self.n_obs = 0
        # slow-deviation neutraliser
        self.ema = None
        self.ema_alpha = 2.0 / 201.0
        self.dev_var = 0.0
        self.cov_zd = 0.0
        self.var_d = 0.0
        self.reg_alpha = 0.005
        self.last_target = 0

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

        mid = float(obs.get("mid", 0.0) or 0.0)
        if mid <= 0.0 and bids and asks:
            mid = 0.5 * (float(bids[0][0]) + float(asks[0][0]))

        evt_b = 0.0
        evt_a = 0.0
        cur_bid = (self._ticks(bids[0][0]), float(bids[0][1])) if bids else None
        cur_ask = (self._ticks(asks[0][0]), float(asks[0][1])) if asks else None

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
                    evt_b = -math.sqrt(sold)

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
                    evt_a = -math.sqrt(bought)

        self.prev_bid = cur_bid
        self.prev_ask = cur_ask

        self.sb = self.decay * self.sb + evt_b
        self.sa = self.decay * self.sa + evt_a
        sig = self.sb - self.sa

        if self.var <= 0.0:
            if sig != 0.0:
                self.var = sig * sig
        else:
            self.var = (1 - self.var_alpha) * self.var + self.var_alpha * sig * sig
        self.n_obs += 1

        if self.var > 1e-12 and self.n_obs > 10:
            z = sig / math.sqrt(self.var)
        else:
            z = 0.0
        z = max(-4.0, min(4.0, z))

        # Neutralise against slow EMA deviation (remove any contrarian/trend loading)
        d = 0.0
        if mid > 0.0:
            if self.ema is None:
                self.ema = mid
            self.ema += self.ema_alpha * (mid - self.ema)
            raw = mid - self.ema
            self.dev_var = 0.99 * self.dev_var + 0.01 * raw * raw if self.dev_var > 0 else raw * raw
            if self.dev_var > 1e-12:
                d = max(-4.0, min(4.0, raw / math.sqrt(self.dev_var)))
        a = self.reg_alpha
        self.cov_zd = (1 - a) * self.cov_zd + a * z * d
        self.var_d = (1 - a) * self.var_d + a * d * d
        beta = self.cov_zd / self.var_d if self.var_d > 1e-6 and self.n_obs > 60 else 0.0
        beta = max(-1.0, min(1.0, beta))
        z_adj = z - beta * d

        cap = int(0.9 * self.max_pos)
        target = int(round(cap * math.tanh(z_adj / 1.3)))
        pos = int(obs.get("position", 0))
        diff = target - pos

        orders = []
        if abs(diff) >= 1:
            q = min(abs(diff), self.max_qty)
            if diff > 0:
                q = min(q, self.max_pos - pos)
                if q > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
            else:
                q = min(q, self.max_pos + pos)
                if q > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
        return orders
