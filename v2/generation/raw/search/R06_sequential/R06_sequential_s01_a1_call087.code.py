# Strategy: Combines weighted order-book depth imbalance with recent signed trade flow to set a target inventory, closes large gaps with market orders, and quotes skewed passive limits around the touch, forcing a small trade whenever it has been idle for two steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxpos = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.last_pos = None
        self.idle = 0
        self.ema_imb = 0.0
        self.ema_flow = 0.0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _rnd(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _valid(self, x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    def _tick(self, obs):
        pos = int(obs.get("position", 0))
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []

        # Track idleness
        if self.last_pos is None or pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        if not self._valid(mid):
            if self._valid(bb) and self._valid(ba):
                mid = 0.5 * (bb + ba)
            elif tp:
                mid = float(tp[-1])
            else:
                return []
        if not self._valid(bb):
            bb = mid - self.tick
        if not self._valid(ba):
            ba = mid + self.tick
        if ba <= bb:
            ba = bb + self.tick

        # Weighted depth imbalance
        bq = 0.0
        aq = 0.0
        for i, lvl in enumerate(bids[:5]):
            try:
                bq += float(lvl[1]) / (i + 1.0)
            except Exception:
                pass
        for i, lvl in enumerate(asks[:5]):
            try:
                aq += float(lvl[1]) / (i + 1.0)
            except Exception:
                pass
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0
        self.ema_imb = 0.6 * self.ema_imb + 0.4 * imb

        # Recent signed trade flow
        flow = 0.0
        if tv:
            recent = np.asarray(tv[-20:], dtype=float)
            recent = recent[np.isfinite(recent)]
            tot = float(np.sum(np.abs(recent))) if recent.size else 0.0
            if tot > 0:
                flow = float(np.sum(recent)) / tot
        self.ema_flow = 0.7 * self.ema_flow + 0.3 * flow

        signal = 0.55 * self.ema_imb + 0.45 * self.ema_flow
        signal = max(-1.0, min(1.0, 1.6 * signal))
        target = int(round(signal * self.maxpos))
        target = max(-self.maxpos, min(self.maxpos, target))
        diff = target - pos

        orders = []

        # Aggressive leg: close big gaps or break idleness
        mkt_dir = 0
        mkt_qty = 0
        if abs(diff) >= 20:
            mkt_dir = 1 if diff > 0 else -1
            mkt_qty = min(self.maxq, abs(diff))
        elif self.idle >= 2:
            if diff != 0:
                mkt_dir = 1 if diff > 0 else -1
                mkt_qty = min(self.maxq, max(1, abs(diff)))
            elif pos != 0:
                mkt_dir = -1 if pos > 0 else 1
                mkt_qty = min(self.maxq, max(1, abs(pos) // 4))
            else:
                mkt_dir = 1 if signal > 0 else (-1 if signal < 0 else (1 if np.random.rand() < 0.5 else -1))
                mkt_qty = 2

        if mkt_dir > 0:
            mkt_qty = min(mkt_qty, self.maxpos - pos)
        elif mkt_dir < 0:
            mkt_qty = min(mkt_qty, self.maxpos + pos)
        if mkt_dir != 0 and mkt_qty > 0:
            orders.append({"side": "buy" if mkt_dir > 0 else "sell", "type": "market", "qty": int(mkt_qty)})
            pos_after = pos + mkt_dir * mkt_qty
        else:
            pos_after = pos

        # Passive skewed quotes
        spread = ba - bb
        if spread > 2.5 * self.tick:
            bid_px = bb + self.tick
            ask_px = ba - self.tick
        else:
            bid_px = bb
            ask_px = ba
        # Lean quotes toward signal
        if signal > 0.3 and spread > 1.5 * self.tick:
            bid_px = min(ba - self.tick, bid_px + self.tick)
        elif signal < -0.3 and spread > 1.5 * self.tick:
            ask_px = max(bb + self.tick, ask_px - self.tick)
        bid_px = self._rnd(bid_px)
        ask_px = self._rnd(ask_px)
        if ask_px <= bid_px:
            ask_px = self._rnd(bid_px + self.tick)

        rem = target - pos_after
        buy_q = int(max(0, min(self.maxq, round(5 + rem / 4.0))))
        sell_q = int(max(0, min(self.maxq, round(5 - rem / 4.0))))
        buy_q = min(buy_q, max(0, self.maxpos - pos_after))
        sell_q = min(sell_q, max(0, self.maxpos + pos_after))

        if buy_q > 0 and bid_px > 0 and len(orders) < self.maxo:
            orders.append({"side": "buy", "type": "limit", "price": float(bid_px), "qty": int(buy_q)})
        if sell_q > 0 and ask_px > 0 and len(orders) < self.maxo:
            orders.append({"side": "sell", "type": "limit", "price": float(ask_px), "qty": int(sell_q)})

        return orders
