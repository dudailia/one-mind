# Strategy: Inventory-skewed market maker that quotes around a microprice/order-flow fair value, improves the spread when it is wide, and adds small market orders to keep trading active and cut inventory risk.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.last_pos = 0
        self.idle = 0
        self.changes = []
        self.mids = []
        self.flow_ema = 0.0
        self.initialized = False

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, 2)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0))

        # Activity tracking
        if self.initialized:
            changed = 1 if pos != self.last_pos else 0
            self.changes.append(changed)
            if len(self.changes) > 60:
                self.changes.pop(0)
            self.idle = 0 if changed else self.idle + 1
        self.initialized = True
        self.last_pos = pos

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")

        if bb is None or ba is None or not np.isfinite(bb) or not np.isfinite(ba) or ba <= bb:
            if mid is None or not np.isfinite(mid):
                return []
            bb = mid - tick
            ba = mid + tick
        if mid is None or not np.isfinite(mid):
            mid = 0.5 * (bb + ba)
        spread = ba - bb

        self.mids.append(mid)
        if len(self.mids) > 100:
            self.mids.pop(0)

        # Book imbalance and microprice
        bq1 = float(bids[0][1]) if bids else 1.0
        aq1 = float(asks[0][1]) if asks else 1.0
        bsum = sum(float(q) for _, q in bids[:3]) if bids else 1.0
        asum = sum(float(q) for _, q in asks[:3]) if asks else 1.0
        imb = (bsum - asum) / (bsum + asum) if (bsum + asum) > 0 else 0.0
        if bq1 + aq1 > 0:
            micro = (bb * aq1 + ba * bq1) / (bq1 + aq1)
        else:
            micro = mid

        # Trade flow
        vols = obs.get("trade_volumes") or []
        recent = vols[-10:]
        if recent:
            tot = sum(abs(v) for v in recent)
            flow = sum(recent) / tot if tot > 0 else 0.0
        else:
            flow = 0.0
        self.flow_ema = 0.7 * self.flow_ema + 0.3 * flow

        signal = max(-1.0, min(1.0, 0.5 * imb + 0.5 * self.flow_ema))

        # Volatility
        vol = 0.0
        if len(self.mids) >= 10:
            m = np.array(self.mids[-30:], dtype=float)
            d = np.diff(m)
            if d.size > 1:
                vol = float(np.std(d))
        vol_ticks = vol / tick if tick > 0 else 0.0

        # Fair value and reservation price
        half = max(spread, 2 * tick) / 2.0
        fair = micro + 0.3 * signal * half
        inv = pos / float(self.max_pos)
        skew = -inv * (2.0 * half + 2.0 * vol)
        res = fair + skew

        # Quote prices
        extra = tick * min(3, int(vol_ticks // 2))
        if spread >= 3 * tick - 1e-9:
            bid_px = bb + tick
            ask_px = ba - tick
        else:
            bid_px = bb
            ask_px = ba
        bid_px = min(bid_px, res - tick * 0.5) - extra
        ask_px = max(ask_px, res + tick * 0.5) + extra
        bid_px = self._floor(min(bid_px, ba - tick))
        ask_px = self._ceil(max(ask_px, bb + tick))
        if ask_px <= bid_px:
            ask_px = round(bid_px + tick, 2)

        # Price band protection
        tps = obs.get("trade_prices") or []
        ref = float(np.mean(tps)) if tps else mid
        lo = ref * 0.955
        hi = ref * 1.045
        bid_px = self._rp(min(max(bid_px, lo), hi))
        ask_px = self._rp(min(max(ask_px, lo), hi))

        orders = []
        base = 5
        bid_qty = int(round(base * (1.0 - inv) * (1.0 + 0.5 * max(0.0, signal))))
        ask_qty = int(round(base * (1.0 + inv) * (1.0 + 0.5 * max(0.0, -signal))))
        bid_qty = max(0, min(self.max_qty, bid_qty, self.max_pos - pos))
        ask_qty = max(0, min(self.max_qty, ask_qty, self.max_pos + pos))

        # Hard inventory control
        hard = int(0.8 * self.max_pos)
        if pos >= hard:
            bid_qty = 0
            q = min(self.max_qty, pos - int(0.6 * self.max_pos))
            if q > 0:
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
        elif pos <= -hard:
            ask_qty = 0
            q = min(self.max_qty, -pos - int(0.6 * self.max_pos))
            if q > 0:
                orders.append({"side": "buy", "type": "market", "qty": int(q)})

        # Activity guarantee
        rate = float(np.mean(self.changes[-30:])) if self.changes else 1.0
        need_activity = self.idle >= 2 or (len(self.changes) >= 15 and rate < 0.45)
        if need_activity and not orders:
            if abs(pos) > 15:
                side = "sell" if pos > 0 else "buy"
            elif signal > 0.05:
                side = "buy"
            elif signal < -0.05:
                side = "sell"
            elif pos != 0:
                side = "sell" if pos > 0 else "buy"
            else:
                side = "buy" if np.random.rand() < 0.5 else "sell"
            q = 2 if abs(pos) <= 15 else 3
            if side == "buy":
                q = min(q, self.max_pos - pos)
            else:
                q = min(q, self.max_pos + pos)
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": int(q)})

        if bid_qty > 0:
            orders.append({"side": "buy", "type": "limit", "price": float(bid_px), "qty": int(bid_qty)})
        if ask_qty > 0:
            orders.append({"side": "sell", "type": "limit", "price": float(ask_px), "qty": int(ask_qty)})

        return orders[: self.max_orders]
