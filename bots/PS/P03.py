import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = params.get("tick_size", 0.01)
        self.max_pos = params.get("max_position", 100)
        self.max_qty = params.get("max_order_qty", 10)
        self.max_orders = params.get("max_orders_per_tick", 10)

        # Risk budget
        self.soft_pos = int(self.max_pos * 0.5)   # target cap on exposure
        self.vol_budget = 0.0015                  # per-step vol at which full size is allowed
        self.base_size = 4
        self.mids = []
        self.peak_equity = None
        self.halted = False
        self.start_equity = None

    def _vol(self):
        if len(self.mids) < 12:
            return None
        m = np.array(self.mids[-60:])
        r = np.diff(np.log(m))
        if len(r) < 5:
            return None
        return float(np.std(r))

    def on_tick(self, obs: dict) -> list:
        orders = []
        mid = obs["mid"]
        pos = obs["position"]
        cash = obs["cash"]
        bb, ba = obs["best_bid"], obs["best_ask"]
        if mid is None or not (mid > 0) or bb is None or ba is None:
            return orders
        if isinstance(mid, float) and math.isnan(mid):
            return orders

        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-200:]

        equity = cash + pos * mid
        if self.start_equity is None:
            self.start_equity = equity
            self.peak_equity = equity
        self.peak_equity = max(self.peak_equity, equity)

        # Drawdown limit: if breached, only reduce risk
        dd = (self.peak_equity - equity) / max(abs(self.start_equity), 1.0)
        reduce_only = dd > 0.02 * 0.5 + 0.0 and (self.peak_equity - equity) > 0.01 * mid * self.max_pos * 0.5

        vol = self._vol()
        if vol is None:
            return orders  # no data, no trade

        # Volatility-scaled size: shrink as vol rises
        scale = min(1.0, self.vol_budget / max(vol, 1e-9))
        cap = int(self.soft_pos * scale)
        size = int(round(self.base_size * scale))

        # Extreme vol: flatten and stand aside
        if vol > 3 * self.vol_budget:
            cap = 0
            size = 0

        spread = obs["spread"]
        # Fair value: mid with mild imbalance tilt from book
        bids, asks = obs["bids"], obs["asks"]
        bq = sum(q for _, q in bids[:3]) if bids else 0
        aq = sum(q for _, q in asks[:3]) if asks else 0
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0
        fair = mid + imb * 0.25 * spread

        # Inventory skew: lean quotes against position
        skew = (pos / max(self.max_pos, 1)) * spread * 2.0
        fair -= skew

        # Exit/reduce if over cap (position exceeds vol-scaled limit)
        if abs(pos) > cap:
            excess = abs(pos) - cap
            q = int(min(self.max_qty, excess))
            if q > 0:
                if pos > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(max(bb, self.tick), 2), "qty": q})
                else:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(ba, 2), "qty": q})
            return orders[: self.max_orders]

        if size <= 0 or reduce_only:
            # reduce-only passive exits
            if pos > 0:
                orders.append({"side": "sell", "type": "limit", "price": round(ba, 2),
                               "qty": int(min(pos, self.max_qty, 3))})
            elif pos < 0:
                orders.append({"side": "buy", "type": "limit", "price": round(bb, 2),
                               "qty": int(min(-pos, self.max_qty, 3))})
            return orders

        # Most days no trade: only quote when spread pays for risk
        if spread < 2 * self.tick - 1e-12:
            # tight spread: only act to reduce inventory
            if pos > 0:
                orders.append({"side": "sell", "type": "limit", "price": round(ba, 2),
                               "qty": int(min(pos, size, self.max_qty))})
            elif pos < 0:
                orders.append({"side": "buy", "type": "limit", "price": round(bb, 2),
                               "qty": int(min(-pos, size, self.max_qty))})
            return orders

        # Passive quotes inside the spread, one tick improvement, never crossing
        buy_px = min(round(bb + self.tick, 2), round(ba - self.tick, 2))
        sell_px = max(round(ba - self.tick, 2), round(bb + self.tick, 2))
        # Skew-aware: shade quotes by fair value
        if fair < mid - 0.5 * spread * 0.5:
            buy_px = round(bb, 2)
        if fair > mid + 0.5 * spread * 0.5:
            sell_px = round(ba, 2)

        room_buy = cap - pos
        room_sell = cap + pos
        bq_ = int(min(size, self.max_qty, room_buy))
        sq_ = int(min(size, self.max_qty, room_sell))

        if bq_ > 0 and buy_px < ba:
            orders.append({"side": "buy", "type": "limit", "price": buy_px, "qty": bq_})
        if sq_ > 0 and sell_px > bb:
            orders.append({"side": "sell", "type": "limit", "price": sell_px, "qty": sq_})

        return orders[: self.max_orders]
