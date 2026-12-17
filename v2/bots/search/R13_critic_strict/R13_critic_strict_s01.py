# Strategy: Inventory-skewed market maker that shifts its quotes toward a fair value built from order-book imbalance, recent signed trade flow and fast/slow EMA trend, takes liquidity with market orders on strong signals, and forces small trades whenever its position has not changed for two steps.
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
        self.ema_fast = None
        self.ema_slow = None
        self.last_mid = None

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _ok(self, x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        pos = int(obs.get("position", 0) or 0)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        mid = obs.get("mid")

        if not self._ok(mid):
            if self._ok(best_bid) and self._ok(best_ask):
                mid = 0.5 * (best_bid + best_ask)
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                tp = obs.get("trade_prices") or []
                if tp:
                    mid = float(tp[-1])
                else:
                    return []
        mid = float(mid)
        self.last_mid = mid

        if not self._ok(best_bid):
            best_bid = mid - self.tick
        if not self._ok(best_ask):
            best_ask = mid + self.tick
        spread = max(best_ask - best_bid, self.tick)

        # Idle tracking
        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        # EMA trend
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
        else:
            self.ema_fast += 0.3 * (mid - self.ema_fast)
            self.ema_slow += 0.05 * (mid - self.ema_slow)
        trend = (self.ema_fast - self.ema_slow) / max(spread, self.tick)
        trend = max(-1.0, min(1.0, trend))

        # Order-book imbalance (distance weighted)
        bq = 0.0
        aq = 0.0
        for i, lvl in enumerate(bids[:5]):
            try:
                bq += float(lvl[1]) / (i + 1)
            except Exception:
                pass
        for i, lvl in enumerate(asks[:5]):
            try:
                aq += float(lvl[1]) / (i + 1)
            except Exception:
                pass
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        # Signed trade flow
        vols = obs.get("trade_volumes") or []
        recent = np.array(vols[-20:], dtype=float) if len(vols) else np.zeros(0)
        if recent.size and np.sum(np.abs(recent)) > 0:
            flow = float(np.sum(recent) / np.sum(np.abs(recent)))
        else:
            flow = 0.0

        signal = 0.45 * imb + 0.35 * flow + 0.20 * trend
        signal = max(-1.0, min(1.0, signal))
        inv = pos / float(self.max_pos)

        orders = []

        # Aggressive / forced trades (at most one market order per step)
        mkt = None
        if abs(inv) > 0.8:
            q = min(self.max_qty, max(1, int(abs(pos) - 0.6 * self.max_pos)))
            mkt = ("sell" if pos > 0 else "buy", q)
        elif abs(signal) > 0.5:
            side = "buy" if signal > 0 else "sell"
            if (side == "buy" and pos < self.max_pos) or (side == "sell" and pos > -self.max_pos):
                mkt = (side, max(1, int(round(abs(signal) * 6))))
        elif self.idle >= 2:
            if abs(signal) > 0.05:
                side = "buy" if signal > 0 else "sell"
            elif pos != 0:
                side = "sell" if pos > 0 else "buy"
            else:
                side = "buy" if np.random.rand() < 0.5 else "sell"
            if side == "buy" and pos >= self.max_pos:
                side = "sell"
            if side == "sell" and pos <= -self.max_pos:
                side = "buy"
            mkt = (side, 3)

        if mkt is not None:
            orders.append({"side": mkt[0], "type": "market", "qty": int(min(self.max_qty, mkt[1]))})

        # Passive quotes around a skewed fair value
        fair = mid + signal * spread * 0.5 - inv * spread * 1.0
        half = max(0.5 * spread, self.tick)
        bid_px = self._rp(fair - half)
        ask_px = self._rp(fair + half)
        bid_px = min(bid_px, self._rp(best_ask - self.tick))
        ask_px = max(ask_px, self._rp(best_bid + self.tick))
        if ask_px <= bid_px:
            ask_px = self._rp(bid_px + self.tick)

        bid_qty = int(round(self.max_qty * max(0.0, min(1.0, 0.6 - 0.8 * inv + 0.3 * signal))))
        ask_qty = int(round(self.max_qty * max(0.0, min(1.0, 0.6 + 0.8 * inv - 0.3 * signal))))

        if bid_qty > 0 and pos < self.max_pos and bid_px > 0:
            orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": bid_qty})
            # second layer one tick deeper
            if len(orders) < self.max_orders and bid_px - self.tick > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._rp(bid_px - self.tick), "qty": max(1, bid_qty // 2)})
        if ask_qty > 0 and pos > -self.max_pos:
            orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": ask_qty})
            if len(orders) < self.max_orders:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._rp(ask_px + self.tick), "qty": max(1, ask_qty // 2)})

        return orders[: self.max_orders]
