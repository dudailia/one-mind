# Strategy: Inventory-skewed market maker that quotes around an order-flow-adjusted microprice and crosses the spread with small orders whenever its position has been unchanged for two steps, so it keeps trading.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.last_pos = None
        self.idle = 0
        self.ema_fast = None
        self.ema_slow = None
        self.vol = 0.0
        self.last_mid = None

    def on_tick(self, obs: dict) -> list:
        try:
            orders = self._run(obs)
            return orders[: self.max_orders]
        except Exception:
            return []

    # ---------- helpers ----------
    def _floor_px(self, x):
        return round(math.floor(x / self.tick + 1e-9) * self.tick, 8)

    def _ceil_px(self, x):
        return round(math.ceil(x / self.tick - 1e-9) * self.tick, 8)

    @staticmethod
    def _ok(x):
        try:
            return x is not None and math.isfinite(float(x)) and float(x) > 0
        except Exception:
            return False

    # ---------- main logic ----------
    def _run(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0) or 0)

        # activity tracking
        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._ok(bb) and bids:
            bb = bids[0][0]
        if not self._ok(ba) and asks:
            ba = asks[0][0]
        if not (self._ok(bb) and self._ok(ba)):
            return []
        bb = float(bb)
        ba = float(ba)
        if ba <= bb:
            return []
        spread = ba - bb
        mid = 0.5 * (bb + ba)

        # volatility / trend state
        if self.last_mid is not None:
            self.vol = 0.95 * self.vol + 0.05 * abs(mid - self.last_mid)
        self.last_mid = mid
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
        self.ema_fast += 0.2 * (mid - self.ema_fast)
        self.ema_slow += 0.02 * (mid - self.ema_slow)

        # book imbalance (weighted top 3 levels)
        wts = (1.0, 0.5, 0.25)
        bq = 0.0
        aq = 0.0
        for i in range(min(3, len(bids))):
            bq += wts[i] * float(bids[i][1])
        for i in range(min(3, len(asks))):
            aq += wts[i] * float(asks[i][1])
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        # microprice from top level
        qb = float(bids[0][1]) if bids else 1.0
        qa = float(asks[0][1]) if asks else 1.0
        micro = (bb * qa + ba * qb) / (qa + qb) if (qa + qb) > 0 else mid

        # trade flow
        tv = obs.get("trade_volumes") or []
        recent = tv[-20:]
        tot = sum(abs(float(v)) for v in recent)
        flow = (sum(float(v) for v in recent) / tot) if tot > 0 else 0.0

        # trend
        trend = (self.ema_fast - self.ema_slow) / max(5.0 * self.vol, tick)
        trend = max(-1.0, min(1.0, trend))

        s = 0.5 * imb + 0.3 * flow + 0.2 * trend
        s = max(-1.0, min(1.0, s))

        # reservation price with inventory skew
        inv = pos / float(self.max_pos)
        width_unit = max(spread, 2 * tick)
        fair = micro + 0.3 * s * width_unit
        res = fair - 1.0 * inv * width_unit

        # half width: join, or improve by a tick when the spread is wide
        if spread >= 3 * tick - 1e-9:
            hw = max(tick, 0.5 * spread - tick)
        else:
            hw = max(tick, 0.5 * spread)
        hw = max(hw, 0.5 * self.vol)

        bid_px = min(self._floor_px(res - hw), round(ba - tick, 8))
        ask_px = max(self._ceil_px(res + hw), round(bb + tick, 8))
        if bid_px >= ask_px:
            bid_px = round(ask_px - tick, 8)

        base = 5.0
        bid_q = int(round(base * (1.0 - inv)))
        ask_q = int(round(base * (1.0 + inv)))
        bid_q = max(0, min(self.max_qty, bid_q, self.max_pos - pos))
        ask_q = max(0, min(self.max_qty, ask_q, self.max_pos + pos))
        if pos >= 0.85 * self.max_pos:
            bid_q = 0
        if pos <= -0.85 * self.max_pos:
            ask_q = 0

        # aggressive action: when idle or on a strong signal
        aggr_dir = 0
        if self.idle >= 2:
            if abs(pos) >= 0.5 * self.max_pos:
                aggr_dir = -1 if pos > 0 else 1
            elif abs(s) > 0.05:
                aggr_dir = 1 if s > 0 else -1
            elif pos != 0:
                aggr_dir = -1 if pos > 0 else 1
            else:
                aggr_dir = 1 if np.random.rand() < 0.5 else -1
        elif abs(s) > 0.7 and spread <= 2 * tick + 1e-9:
            d = 1 if s > 0 else -1
            if d * pos < 0.5 * self.max_pos:
                aggr_dir = d

        orders = []
        if aggr_dir > 0:
            room = self.max_pos - pos
            top = int(asks[0][1]) if asks else 2
            q = min(3 if pos < 0 else 2, room, max(1, top), self.max_qty)
            if q > 0:
                orders.append({"side": "buy", "type": "limit", "price": round(ba, 8), "qty": int(q)})
                ask_q = 0  # avoid self-matching
        elif aggr_dir < 0:
            room = self.max_pos + pos
            top = int(bids[0][1]) if bids else 2
            q = min(3 if pos > 0 else 2, room, max(1, top), self.max_qty)
            if q > 0:
                orders.append({"side": "sell", "type": "limit", "price": round(bb, 8), "qty": int(q)})
                bid_q = 0

        # passive quotes (two layers per side)
        if bid_q > 0:
            orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": int(bid_q)})
            q2 = max(1, bid_q // 2)
            if bid_q + q2 <= self.max_pos - pos:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(bid_px - 2 * tick, 8), "qty": int(q2)})
        if ask_q > 0:
            orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": int(ask_q)})
            q2 = max(1, ask_q // 2)
            if ask_q + q2 <= self.max_pos + pos:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(ask_px + 2 * tick, 8), "qty": int(q2)})

        return orders
