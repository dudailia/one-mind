# Strategy: Inventory-skewed passive market maker that leans its quotes on top-of-book imbalance and recent signed trade flow, fades large deviations from a slow EMA, and crosses the spread with small market orders whenever it has been idle for two steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.ema_fast = None
        self.ema_slow = None
        self.var = 0.0
        self.last_mid = None
        self.last_pos = 0
        self.idle = 0

    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(obs.get("best_ask", 0.0) or 0.0)
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []

        # Idle tracking
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        if not (mid > 0) or not math.isfinite(mid):
            if bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            elif bb > 0:
                mid = bb
            elif ba > 0:
                mid = ba
            else:
                return []
        if not (bb > 0):
            bb = mid - tick
        if not (ba > 0) or ba <= bb:
            ba = bb + tick
        spread = max(ba - bb, tick)

        # EMAs and volatility
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
            self.last_mid = mid
            self.var = (tick * 2) ** 2
        ret = mid - self.last_mid
        self.last_mid = mid
        self.var = 0.97 * self.var + 0.03 * ret * ret
        self.ema_fast += 0.2 * (mid - self.ema_fast)
        self.ema_slow += 0.02 * (mid - self.ema_slow)
        vol = math.sqrt(max(self.var, 1e-8))

        # Book imbalance (top 3 levels)
        bq = sum(float(q) for _, q in bids[:3]) if bids else 0.0
        aq = sum(float(q) for _, q in asks[:3]) if asks else 0.0
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        # Signed trade flow (last 20 trades)
        tv = obs.get("trade_volumes", []) or []
        recent = tv[-20:]
        tot = sum(abs(float(v)) for v in recent)
        flow = sum(float(v) for v in recent) / tot if tot > 0 else 0.0

        # Mean-reversion against slow EMA, scaled by vol
        z = (mid - self.ema_slow) / (vol * 6.0 + 1e-9)
        z = max(-2.0, min(2.0, z))

        signal = 0.5 * imb + 0.35 * flow - 0.25 * z
        signal = max(-1.0, min(1.0, signal))
        target = int(round(signal * 0.7 * self.max_pos))

        # Fair value with inventory skew
        inv_frac = pos / float(self.max_pos)
        fair = mid + signal * spread * 0.6 - inv_frac * max(spread, 2 * tick) * 1.5
        half = max(spread * 0.4, tick)

        bid_px = fair - half
        ask_px = fair + half
        # Don't cross passively; improve inside if spread is wide
        inside_bid = bb + tick if spread > 2 * tick + 1e-9 else bb
        inside_ask = ba - tick if spread > 2 * tick + 1e-9 else ba
        bid_px = min(bid_px, inside_bid)
        ask_px = max(ask_px, inside_ask)
        bid_px = self._rt(bid_px)
        ask_px = self._rt(ask_px)
        if ask_px <= bid_px:
            ask_px = self._rt(bid_px + tick)
        bid_px = max(bid_px, tick)

        orders = []
        room_buy = self.max_pos - pos
        room_sell = self.max_pos + pos

        diff = target - pos
        base = max(2, self.max_qty // 2)
        bqty = base + max(0, min(self.max_qty - base, diff // 4))
        sqty = base + max(0, min(self.max_qty - base, -diff // 4))
        bqty = int(max(0, min(bqty, self.max_qty, room_buy)))
        sqty = int(max(0, min(sqty, self.max_qty, room_sell)))

        # Aggressive action if idle, or strong disagreement with target
        mkt = None
        if self.idle >= 2 or abs(diff) > 0.5 * self.max_pos:
            q = int(min(self.max_qty, max(2, abs(diff) // 3)))
            if diff > 0 and room_buy > 0:
                mkt = ("buy", min(q, room_buy))
            elif diff < 0 and room_sell > 0:
                mkt = ("sell", min(q, room_sell))
            else:
                # Near target: nudge toward flat, or by signal sign
                if pos > 0 and room_sell > 0:
                    mkt = ("sell", min(3, room_sell))
                elif pos < 0 and room_buy > 0:
                    mkt = ("buy", min(3, room_buy))
                elif signal >= 0 and room_buy > 0:
                    mkt = ("buy", min(3, room_buy))
                elif room_sell > 0:
                    mkt = ("sell", min(3, room_sell))

        if mkt is not None and mkt[1] > 0:
            orders.append({"side": mkt[0], "type": "market", "qty": int(mkt[1])})
            if mkt[0] == "buy":
                bqty = int(max(0, min(bqty, room_buy - mkt[1])))
            else:
                sqty = int(max(0, min(sqty, room_sell - mkt[1])))

        if bqty > 0:
            orders.append({"side": "buy", "type": "limit", "price": float(bid_px), "qty": bqty})
        if sqty > 0:
            orders.append({"side": "sell", "type": "limit", "price": float(ask_px), "qty": sqty})

        # Second layer one tick deeper for extra fill chance
        if len(orders) < self.max_orders:
            b2 = int(max(0, min(3, room_buy - bqty)))
            s2 = int(max(0, min(3, room_sell - sqty)))
            if b2 > 0 and bid_px - tick > 0:
                orders.append({"side": "buy", "type": "limit", "price": float(self._rt(bid_px - tick)), "qty": b2})
            if s2 > 0:
                orders.append({"side": "sell", "type": "limit", "price": float(self._rt(ask_px + tick)), "qty": s2})

        return orders[: self.max_orders]
