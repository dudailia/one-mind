# Strategy: Inventory-skewed market maker that quotes around a fair value tilted by order-book imbalance and recent trade flow, and sends small marketable orders in the signal direction whenever its position has been flat for two steps, so it always stays active.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.last_pos = 0
        self.idle = 0
        self.mid_hist = []
        self.ema_fast = None
        self.ema_slow = None
        self.flow_ema = 0.0

    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _floor_t(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, 2)

    def _ceil_t(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0))
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")

        def ok(x):
            return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

        if not ok(mid):
            if ok(bb) and ok(ba):
                mid = 0.5 * (bb + ba)
            else:
                tp = obs.get("trade_prices") or []
                if not tp:
                    return []
                mid = float(tp[-1])
        if not ok(bb):
            bb = mid - tick
        if not ok(ba):
            ba = mid + tick
        if ba <= bb:
            ba = bb + tick
        spread = ba - bb

        # Reference price estimate for band clamping
        self.mid_hist.append(mid)
        if len(self.mid_hist) > 300:
            self.mid_hist.pop(0)
        tp = obs.get("trade_prices") or []
        ref = float(np.mean(self.mid_hist))
        if tp and len(self.mid_hist) < 50:
            ref = float(np.mean(tp))
        lo_band = ref * 0.952
        hi_band = ref * 1.048

        # Order book imbalance (top 3 levels, weighted)
        bv = 0.0
        av = 0.0
        w = [1.0, 0.6, 0.35]
        for i in range(min(3, len(bids))):
            bv += w[i] * float(bids[i][1])
        for i in range(min(3, len(asks))):
            av += w[i] * float(asks[i][1])
        imb = (bv - av) / (bv + av) if (bv + av) > 0 else 0.0

        # Trade flow
        tv = obs.get("trade_volumes") or []
        recent = tv[-15:]
        if recent:
            s = float(sum(recent))
            a = float(sum(abs(x) for x in recent))
            flow = s / a if a > 0 else 0.0
        else:
            flow = 0.0
        self.flow_ema = 0.7 * self.flow_ema + 0.3 * flow

        # Short-term trend
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
        self.ema_fast += 0.3 * (mid - self.ema_fast)
        self.ema_slow += 0.05 * (mid - self.ema_slow)
        trend = (self.ema_fast - self.ema_slow) / max(spread, tick)
        trend = max(-1.0, min(1.0, trend))

        signal = 0.5 * imb + 0.35 * self.flow_ema + 0.15 * trend
        signal = max(-1.0, min(1.0, signal))

        inv = pos / float(self.max_pos)
        base = max(spread, 2 * tick)
        fair = mid + signal * 0.5 * base
        reservation = fair - inv * 1.5 * base

        half = max(tick, 0.5 * spread - tick)
        bid_px = self._floor_t(reservation - half)
        ask_px = self._ceil_t(reservation + half)

        # Don't improve more than one tick inside, never cross
        bid_px = min(bid_px, self._rt(bb + tick) if spread > 2 * tick + 1e-9 else self._rt(bb))
        ask_px = max(ask_px, self._rt(ba - tick) if spread > 2 * tick + 1e-9 else self._rt(ba))
        bid_px = min(bid_px, self._rt(ba - tick))
        ask_px = max(ask_px, self._rt(bb + tick))
        if ask_px <= bid_px:
            ask_px = self._rt(bid_px + tick)

        bid_px = max(min(bid_px, self._floor_t(hi_band)), self._ceil_t(lo_band))
        ask_px = min(max(ask_px, self._ceil_t(lo_band)), self._floor_t(hi_band))

        orders = []
        room_buy = self.max_pos - pos
        room_sell = self.max_pos + pos

        # Forced activity / inventory control with marketable limits
        forced_side = None
        forced_qty = 0
        if abs(inv) > 0.85:
            forced_side = "sell" if pos > 0 else "buy"
            forced_qty = min(self.max_q, abs(pos) - int(0.6 * self.max_pos))
        elif self.idle >= 2:
            if abs(signal) > 0.15:
                forced_side = "buy" if signal > 0 else "sell"
            elif pos != 0:
                forced_side = "sell" if pos > 0 else "buy"
            else:
                forced_side = "buy" if np.random.rand() < 0.5 else "sell"
            # If signal direction would push inventory too far, reduce instead
            if forced_side == "buy" and inv > 0.5:
                forced_side = "sell"
            elif forced_side == "sell" and inv < -0.5:
                forced_side = "buy"
            forced_qty = 2 if abs(signal) < 0.4 else 3

        if forced_side is not None and forced_qty > 0:
            if forced_side == "buy" and room_buy > 0:
                top_q = int(asks[0][1]) if asks else forced_qty
                q = max(1, min(forced_qty, room_buy, self.max_q, max(1, top_q)))
                px = min(self._rt(ba), self._floor_t(hi_band))
                orders.append({"side": "buy", "type": "limit", "price": px, "qty": int(q)})
                room_buy -= q
            elif forced_side == "sell" and room_sell > 0:
                top_q = int(bids[0][1]) if bids else forced_qty
                q = max(1, min(forced_qty, room_sell, self.max_q, max(1, top_q)))
                px = max(self._rt(bb), self._ceil_t(lo_band))
                orders.append({"side": "sell", "type": "limit", "price": px, "qty": int(q)})
                room_sell -= q

        # Passive quotes, sized against inventory
        bid_q = int(round(self.max_q * (1.0 - max(0.0, inv) * 1.1)))
        ask_q = int(round(self.max_q * (1.0 + min(0.0, inv) * 1.1)))
        bid_q = max(0, min(bid_q, self.max_q, room_buy))
        ask_q = max(0, min(ask_q, self.max_q, room_sell))

        if bid_q > 0 and bid_px > 0:
            orders.append({"side": "buy", "type": "limit", "price": float(bid_px), "qty": bid_q})
            room_buy -= bid_q
        if ask_q > 0 and ask_px > 0:
            orders.append({"side": "sell", "type": "limit", "price": float(ask_px), "qty": ask_q})
            room_sell -= ask_q

        # Deeper second level for extra capture
        deep = 2 * tick + max(0.0, spread - 2 * tick) * 0.5
        bid2 = self._floor_t(bid_px - deep)
        ask2 = self._ceil_t(ask_px + deep)
        bq2 = max(0, min(self.max_q // 2, room_buy))
        aq2 = max(0, min(self.max_q // 2, room_sell))
        if inv > 0.3:
            bq2 = 0
        if inv < -0.3:
            aq2 = 0
        if bq2 > 0 and bid2 > 0 and bid2 >= lo_band:
            orders.append({"side": "buy", "type": "limit", "price": float(bid2), "qty": int(bq2)})
        if aq2 > 0 and ask2 <= hi_band:
            orders.append({"side": "sell", "type": "limit", "price": float(ask2), "qty": int(aq2)})

        return orders[: self.max_orders]
