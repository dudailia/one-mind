# Strategy: Inventory-skewed market maker that tilts its quotes using order-book imbalance and recent trade flow, crossing the spread on strong signals or when idle to stay active.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.soft = int(0.6 * self.max_pos)
        self.last_pos = None
        self.idle = 0
        self.ref = None
        self.vol = None
        self.prev_mid = None
        self.sig_ema = 0.0

    def _rp(self, px):
        return round(round(px / self.tick) * self.tick, 2)

    def _floor(self, px):
        return round(math.floor(px / self.tick + 1e-9) * self.tick, 2)

    def _ceil(self, px):
        return round(math.ceil(px / self.tick - 1e-9) * self.tick, 2)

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
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")

        def ok(x):
            return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

        if not ok(mid):
            if ok(bb) and ok(ba):
                mid = 0.5 * (bb + ba)
            else:
                return []
        if not ok(bb):
            bb = mid - tick
        if not ok(ba):
            ba = mid + tick
        if ba <= bb:
            ba = bb + tick
        spread = ba - bb

        # Idle tracking
        if self.last_pos is None or pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # Reference price estimate (for band)
        tps = obs.get("trade_prices") or []
        last_tp = tps[-1] if tps and ok(tps[-1]) else mid
        if self.ref is None:
            self.ref = float(np.mean([p for p in tps if ok(p)])) if tps else mid
        self.ref += (last_tp - self.ref) * (2.0 / 301.0)
        lo_band = self.ref * 0.951
        hi_band = self.ref * 1.049

        # Volatility estimate
        if self.prev_mid is not None:
            d = abs(mid - self.prev_mid)
            self.vol = d if self.vol is None else 0.95 * self.vol + 0.05 * d
        self.prev_mid = mid
        vol = self.vol if self.vol is not None else tick

        # Book imbalance
        w = [1.0, 0.6, 0.35, 0.2, 0.1]
        bq = 0.0
        aq = 0.0
        for i, lvl in enumerate(bids[:5]):
            bq += w[i] * float(lvl[1])
        for i, lvl in enumerate(asks[:5]):
            aq += w[i] * float(lvl[1])
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        # Trade flow
        tv = obs.get("trade_volumes") or []
        recent = tv[-20:]
        if recent:
            arr = np.asarray(recent, dtype=float)
            ws = np.linspace(0.3, 1.0, len(arr))
            den = float(np.sum(np.abs(arr) * ws))
            flow = float(np.sum(arr * ws)) / den if den > 0 else 0.0
        else:
            flow = 0.0

        raw_sig = 0.6 * imb + 0.4 * flow
        self.sig_ema = 0.5 * self.sig_ema + 0.5 * raw_sig
        sig = max(-1.0, min(1.0, self.sig_ema))

        # Fair value with signal tilt and inventory skew
        unit = max(0.5 * spread, tick, vol)
        inv = pos / float(self.max_pos)
        fair = mid + 0.8 * sig * unit - 1.2 * inv * max(spread, 2 * tick)
        half = max(tick, 0.25 * spread)

        bid_px = self._floor(fair - half)
        ask_px = self._ceil(fair + half)
        bid_px = min(bid_px, self._rp(ba - tick))
        ask_px = max(ask_px, self._rp(bb + tick))
        bid_px = max(bid_px, self._rp(bb - 3 * tick))
        ask_px = min(ask_px, self._rp(ba + 3 * tick))
        if ask_px <= bid_px:
            ask_px = self._rp(bid_px + tick)
        bid_px = min(max(bid_px, self._ceil(lo_band)), self._floor(hi_band))
        ask_px = min(max(ask_px, self._ceil(lo_band)), self._floor(hi_band))

        buy_room = self.max_pos - pos
        sell_room = self.max_pos + pos

        orders = []
        take_side = None
        take_qty = 0

        # Inventory hard control
        if pos > self.soft and spread <= 3 * tick:
            take_side, take_qty = "sell", min(self.max_qty, 3 + (pos - self.soft) // 5)
        elif pos < -self.soft and spread <= 3 * tick:
            take_side, take_qty = "buy", min(self.max_qty, 3 + (-pos - self.soft) // 5)
        # Strong signal taking
        elif abs(sig) > 0.55 and spread <= 2 * tick + 1e-9:
            if sig > 0 and pos < self.soft:
                take_side, take_qty = "buy", 3
            elif sig < 0 and pos > -self.soft:
                take_side, take_qty = "sell", 3
        # Activity guarantee
        if take_side is None and self.idle >= 2:
            if pos > 20:
                take_side = "sell"
            elif pos < -20:
                take_side = "buy"
            elif sig > 0.05:
                take_side = "buy"
            elif sig < -0.05:
                take_side = "sell"
            elif pos != 0:
                take_side = "sell" if pos > 0 else "buy"
            else:
                take_side = "buy" if np.random.rand() < 0.5 else "sell"
            take_qty = 2

        if take_side == "buy":
            q = min(take_qty, self.max_qty, buy_room)
            if q > 0:
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
                buy_room -= q
            else:
                take_side = None
        elif take_side == "sell":
            q = min(take_qty, self.max_qty, sell_room)
            if q > 0:
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                sell_room -= q
            else:
                take_side = None

        # Passive quotes, sized against inventory
        base = 5.0
        bid_q1 = int(round(base * max(0.0, 1.0 - inv) * (1.0 + 0.4 * sig)))
        ask_q1 = int(round(base * max(0.0, 1.0 + inv) * (1.0 - 0.4 * sig)))
        bid_q2 = int(round(0.6 * base * max(0.0, 1.0 - inv)))
        ask_q2 = int(round(0.6 * base * max(0.0, 1.0 + inv)))

        if take_side != "sell":
            for px, q in ((bid_px, bid_q1), (self._rp(bid_px - tick), bid_q2)):
                q = min(q, self.max_qty, buy_room)
                if q > 0 and px > 0 and len(orders) < self.max_orders:
                    orders.append({"side": "buy", "type": "limit", "price": px, "qty": int(q)})
                    buy_room -= q
        if take_side != "buy":
            for px, q in ((ask_px, ask_q1), (self._rp(ask_px + tick), ask_q2)):
                q = min(q, self.max_qty, sell_room)
                if q > 0 and px > 0 and len(orders) < self.max_orders:
                    orders.append({"side": "sell", "type": "limit", "price": px, "qty": int(q)})
                    sell_room -= q

        return orders[: self.max_orders]
