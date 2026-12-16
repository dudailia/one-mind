# Strategy: Skewed market maker that quotes around a microprice/order-flow fair value, scales size and skew with inventory, and uses small market orders to unwind risk and stay active whenever its position has not changed recently.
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
        self.ema_mid = None
        self.vol = None
        self.last_mid = None

    def _r(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, 2)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, 2)

    @staticmethod
    def _ok(x):
        try:
            return x is not None and math.isfinite(float(x)) and float(x) > 0
        except Exception:
            return False

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")

        # activity tracking
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        if not (self._ok(bb) and self._ok(ba)) or ba <= bb:
            # degraded book: unwind with tiny market orders only
            orders = []
            if pos > 0:
                orders.append({"side": "sell", "type": "market", "qty": min(self.max_qty, pos, 3)})
            elif pos < 0:
                orders.append({"side": "buy", "type": "market", "qty": min(self.max_qty, -pos, 3)})
            return orders

        bb = float(bb)
        ba = float(ba)
        if not self._ok(mid):
            mid = 0.5 * (bb + ba)
        mid = float(mid)
        spread = ba - bb

        # volatility estimate
        if self.last_mid is not None:
            d = abs(mid - self.last_mid)
            self.vol = d if self.vol is None else 0.95 * self.vol + 0.05 * d
        self.last_mid = mid
        self.ema_mid = mid if self.ema_mid is None else 0.97 * self.ema_mid + 0.03 * mid
        vol = self.vol if self.vol is not None else tick

        # microprice from top level
        bq = float(bids[0][1]) if bids else 1.0
        aq = float(asks[0][1]) if asks else 1.0
        tot = bq + aq
        micro = (bb * aq + ba * bq) / tot if tot > 0 else mid

        # depth imbalance over visible levels
        sb = sum(float(q) for _, q in bids[:5]) if bids else 0.0
        sa = sum(float(q) for _, q in asks[:5]) if asks else 0.0
        imb = (sb - sa) / (sb + sa) if (sb + sa) > 0 else 0.0

        # recent trade flow
        tv = obs.get("trade_volumes") or []
        recent = tv[-20:]
        flow = 0.0
        if recent:
            s = float(sum(recent))
            a = float(sum(abs(v) for v in recent))
            flow = s / a if a > 0 else 0.0

        fair = micro + 0.25 * spread * imb + 0.15 * spread * flow
        signal = fair - mid  # positive => expect up

        # inventory skew
        inv = pos / float(self.max_pos)
        skew = inv * max(2.0 * tick, 1.5 * vol + 0.5 * spread)

        center = fair - skew
        half = max(tick, 0.5 * spread - tick, 0.6 * vol)
        bid_px = self._floor(center - half)
        ask_px = self._ceil(center + half)

        # stay at or inside the touch, never cross passively
        bid_px = min(bid_px, self._r(ba - tick))
        ask_px = max(ask_px, self._r(bb + tick))
        # don't quote worse than a few ticks off the touch
        bid_px = max(bid_px, self._r(bb - 3 * tick))
        ask_px = min(ask_px, self._r(ba + 3 * tick))
        if bid_px >= ask_px:
            if inv > 0:
                bid_px = self._r(ask_px - tick)
            else:
                ask_px = self._r(bid_px + tick)

        # price band against reference
        tp = obs.get("trade_prices") or []
        if tp:
            ref = float(np.mean(np.asarray(tp, dtype=float)))
            lo = self._ceil(ref * 0.95 + tick)
            hi = self._floor(ref * 1.05 - tick)
            bid_px = min(max(bid_px, lo), hi)
            ask_px = min(max(ask_px, lo), hi)
            if bid_px >= ask_px:
                bid_px = self._r(ask_px - tick)

        # size scaled by inventory room
        room_buy = self.max_pos - pos
        room_sell = self.max_pos + pos
        buy_q = int(round(self.max_qty * max(0.0, 1.0 - max(0.0, inv) * 1.2)))
        sell_q = int(round(self.max_qty * max(0.0, 1.0 + min(0.0, inv) * 1.2)))
        buy_q = max(0, min(buy_q, room_buy, self.max_qty))
        sell_q = max(0, min(sell_q, room_sell, self.max_qty))

        orders = []
        mkt_side = None
        mkt_qty = 0

        # hard risk control
        if pos > 0.7 * self.max_pos:
            mkt_side, mkt_qty = "sell", min(self.max_qty, 4, pos)
        elif pos < -0.7 * self.max_pos:
            mkt_side, mkt_qty = "buy", min(self.max_qty, 4, -pos)
        elif self.idle >= 2:
            # keep active: reduce inventory if meaningful, else follow signal
            if abs(pos) >= 15:
                mkt_side = "sell" if pos > 0 else "buy"
                mkt_qty = min(3, abs(pos))
            else:
                if signal > 0:
                    mkt_side = "buy"
                elif signal < 0:
                    mkt_side = "sell"
                else:
                    mkt_side = "sell" if pos > 0 else "buy"
                mkt_qty = 1 if spread > 2 * tick else 2
        elif abs(signal) > 0.6 * spread and spread <= 2 * tick + 1e-9:
            # strong directional signal with tight spread: take liquidity
            if signal > 0 and pos < 0.4 * self.max_pos:
                mkt_side, mkt_qty = "buy", 2
            elif signal < 0 and pos > -0.4 * self.max_pos:
                mkt_side, mkt_qty = "sell", 2

        if mkt_side is not None and mkt_qty > 0:
            if mkt_side == "buy":
                mkt_qty = min(mkt_qty, room_buy)
                buy_q = max(0, min(buy_q, room_buy - mkt_qty))
            else:
                mkt_qty = min(mkt_qty, room_sell)
                sell_q = max(0, min(sell_q, room_sell - mkt_qty))
            if mkt_qty > 0:
                orders.append({"side": mkt_side, "type": "market", "qty": int(mkt_qty)})

        if buy_q > 0 and bid_px > 0:
            orders.append({"side": "buy", "type": "limit", "price": float(bid_px), "qty": int(buy_q)})
        if sell_q > 0 and ask_px > 0:
            orders.append({"side": "sell", "type": "limit", "price": float(ask_px), "qty": int(sell_q)})

        return orders[: self.max_orders]
