import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = params.get("tick_size", 0.01)
        self.max_pos = params.get("max_position", 100)
        self.max_qty = params.get("max_order_qty", 10)
        self.max_orders = params.get("max_orders_per_tick", 10)
        self.entry_price = None
        self.peak = None
        self.last_step_buy = -100

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            pos = int(obs["position"])
            mid = obs["mid"]
            bb = obs["best_bid"]
            ba = obs["best_ask"]
            step = obs["step"]
            if mid is None or not (mid == mid) or bb is None or ba is None:
                return []
            prices = obs.get("trade_prices", []) or []
            vols = obs.get("trade_volumes", []) or []

            # "Group chat" crowd signal: net signed flow of recent trades
            recent = vols[-20:]
            flow = float(sum(recent))
            tot = float(sum(abs(v) for v in recent)) + 1e-9
            imb = flow / tot  # -1..1

            # Book imbalance: everyone's buying?
            bq = sum(q for _, q in obs["bids"][:3])
            aq = sum(q for _, q in obs["asks"][:3])
            bimb = (bq - aq) / (bq + aq + 1e-9)

            # Momentum
            mom = 0.0
            if len(prices) >= 10:
                mom = prices[-1] - np.mean(prices[-10:])
            slow = 0.0
            if len(prices) >= 30:
                slow = prices[-1] - np.mean(prices[-30:])

            crowd = imb + 0.5 * bimb
            remaining_buy = self.max_pos - pos
            remaining_sell = self.max_pos + pos

            # Track entry / peak for panic exit
            if pos > 0:
                if self.entry_price is None:
                    self.entry_price = mid
                self.peak = mid if self.peak is None else max(self.peak, mid)
            else:
                self.entry_price = None
                self.peak = None

            # Capitulation: only on a really deep drawdown with sellers dominant
            if pos > 20 and self.entry_price is not None:
                dd = (self.entry_price - mid) / self.entry_price
                from_peak = (self.peak - mid) / self.peak if self.peak else 0
                if (dd > 0.04 or from_peak > 0.06) and crowd < -0.5:
                    q = min(self.max_qty, pos)
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                    return orders

            # Core belief: buy when everyone is buying
            if crowd > 0.15 and (mom > 0 or slow > 0) and remaining_buy > 0:
                q = min(self.max_qty, remaining_buy)
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
                # pile in more passively (leverage up when excited)
                if crowd > 0.4 and remaining_buy - q > 0:
                    q2 = min(self.max_qty, remaining_buy - q)
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._round(ba), "qty": int(q2)})
                self.last_step_buy = step
            # Buy the dip: support will come
            elif remaining_buy > 0 and pos < 80 and (mom < 0 or slow < 0) and crowd > -0.4:
                q = min(self.max_qty, remaining_buy)
                orders.append({"side": "buy", "type": "limit",
                               "price": self._round(bb + self.tick if obs["spread"] > 2 * self.tick else bb),
                               "qty": int(q)})
                if pos < 40:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._round(bb - self.tick), "qty": int(min(self.max_qty, remaining_buy))})
            # When near full and crowd cools, offer to sell into strength
            if pos > 60 and crowd < 0.0 and mom > 0:
                q = min(self.max_qty, pos)
                orders.append({"side": "sell", "type": "limit",
                               "price": self._round(ba + self.tick), "qty": int(q)})
            elif pos >= self.max_pos - 5:
                q = min(self.max_qty, pos)
                orders.append({"side": "sell", "type": "limit",
                               "price": self._round(ba + 2 * self.tick), "qty": int(q)})

            # Never short aggressively; if short, cover
            if pos < 0:
                q = min(self.max_qty, -pos)
                orders.append({"side": "buy", "type": "market", "qty": int(q)})

            return orders[: self.max_orders]
        except Exception:
            return []
