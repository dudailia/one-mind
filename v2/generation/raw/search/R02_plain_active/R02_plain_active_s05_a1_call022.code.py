# Strategy: Inventory-skewed market maker quoting around an imbalance- and flow-adjusted microprice, adding small aggressive trades on strong signals, on inventory breaches, and whenever the position has gone unchanged for two steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.last_pos = 0
        self.idle = 0
        self.ref = None
        self.vol = None
        self.prev_mid = None
        self.base_qty = max(1, min(6, self.max_qty))

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    # ---------- helpers ----------
    def _valid(self, x):
        try:
            x = float(x)
        except Exception:
            return None
        if not math.isfinite(x) or x <= 0:
            return None
        return x

    def _rnd(self, px):
        return round(round(px / self.tick) * self.tick, 8)

    def _clamp(self, px, lo, hi):
        if px < lo:
            px = lo
        if px > hi:
            px = hi
        return max(self.tick, px)

    # ---------- main logic ----------
    def _tick(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0) or 0)

        # activity tracking
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        bb = self._valid(obs.get("best_bid"))
        ba = self._valid(obs.get("best_ask"))
        if bb is None and len(bids) > 0:
            bb = self._valid(bids[0][0])
        if ba is None and len(asks) > 0:
            ba = self._valid(asks[0][0])
        mid = self._valid(obs.get("mid"))

        if bb is None and ba is None:
            if mid is None:
                return []
            bb = mid - tick
            ba = mid + tick
        elif bb is None:
            bb = ba - 2 * tick
        elif ba is None:
            ba = bb + 2 * tick
        if ba <= bb:
            ba = bb + tick
        if mid is None:
            mid = 0.5 * (bb + ba)
        spread = max(tick, ba - bb)

        # volatility estimate (EMA of absolute mid changes)
        if self.prev_mid is not None:
            d = abs(mid - self.prev_mid)
            self.vol = d if self.vol is None else 0.95 * self.vol + 0.05 * d
        self.prev_mid = mid
        vol = self.vol if self.vol is not None else tick

        # reference price proxy for the band
        tps = obs.get("trade_prices") or []
        if self.ref is None:
            vals = [float(p) for p in tps if self._valid(p) is not None]
            self.ref = float(np.mean(vals)) if len(vals) > 0 else mid
        else:
            self.ref += (mid - self.ref) / 150.0
        lo = self.ref * 0.965
        hi = self.ref * 1.035

        # order book imbalance (weighted top 3 levels)
        w = (1.0, 0.5, 0.25)
        bv = 0.0
        av = 0.0
        for i in range(min(3, len(bids))):
            bv += w[i] * max(0.0, float(bids[i][1]))
        for i in range(min(3, len(asks))):
            av += w[i] * max(0.0, float(asks[i][1]))
        imb = (bv - av) / (bv + av) if (bv + av) > 0 else 0.0

        # microprice from top level
        b1 = float(bids[0][1]) if len(bids) > 0 else 0.0
        a1 = float(asks[0][1]) if len(asks) > 0 else 0.0
        if b1 + a1 > 0:
            micro = (ba * b1 + bb * a1) / (b1 + a1)
        else:
            micro = mid

        # recent signed trade flow
        tv = obs.get("trade_volumes") or []
        tv = [float(v) for v in tv[-15:]]
        tot = sum(abs(v) for v in tv)
        flow = sum(tv) / tot if tot > 0 else 0.0

        signal = 0.6 * imb + 0.4 * flow

        # reservation price with inventory skew
        inv = pos / float(self.max_pos) if self.max_pos > 0 else 0.0
        fair = micro + 0.3 * spread * flow
        skew = inv * max(2.0 * spread, 4.0 * vol, 3.0 * tick)
        res = fair - skew
        half = max(tick, 0.4 * spread, 1.5 * vol)

        bid_px = math.floor((res - half) / tick + 1e-9) * tick
        ask_px = math.ceil((res + half) / tick - 1e-9) * tick
        bid_px = min(bid_px, ba - tick)
        ask_px = max(ask_px, bb + tick)
        if ask_px <= bid_px:
            ask_px = bid_px + tick
        bid_px = self._clamp(bid_px, lo, hi)
        ask_px = self._clamp(ask_px, lo, hi)
        if ask_px <= bid_px:
            ask_px = bid_px + tick

        room_buy = max(0, self.max_pos - pos)
        room_sell = max(0, self.max_pos + pos)

        orders = []

        # ---------- aggressive component ----------
        mo_side = None
        mo_qty = 0
        if abs(inv) >= 0.8:
            mo_side = "sell" if pos > 0 else "buy"
            mo_qty = min(self.max_qty, abs(pos) - int(0.6 * self.max_pos))
        elif abs(signal) > 0.55 and spread <= 3 * tick:
            mo_side = "buy" if signal > 0 else "sell"
            mo_qty = 3
        elif self.idle >= 2:
            if abs(signal) > 0.1:
                mo_side = "buy" if signal > 0 else "sell"
            elif pos != 0:
                mo_side = "sell" if pos > 0 else "buy"
            else:
                mo_side = "buy" if np.random.rand() < 0.5 else "sell"
            mo_qty = 2

        if mo_side is not None:
            room = room_buy if mo_side == "buy" else room_sell
            if room <= 0:
                mo_side = "sell" if mo_side == "buy" else "buy"
                room = room_buy if mo_side == "buy" else room_sell
            mo_qty = int(max(0, min(mo_qty, self.max_qty, room)))
            if mo_qty > 0:
                orders.append({"side": mo_side, "type": "market", "qty": mo_qty})
                if mo_side == "buy":
                    room_buy -= mo_qty
                    room_sell += mo_qty
                else:
                    room_sell -= mo_qty
                    room_buy += mo_qty

        # ---------- passive quotes ----------
        base = self.base_qty
        bq = int(round(base * (1.0 - inv)))
        aq = int(round(base * (1.0 + inv)))
        bq = max(0, min(self.max_qty, bq, room_buy))
        aq = max(0, min(self.max_qty, aq, room_sell))

        if bq > 0:
            orders.append({"side": "buy", "type": "limit", "price": self._rnd(bid_px), "qty": bq})
            rem = min(self.max_qty, room_buy - bq, base)
            if rem > 0:
                px2 = self._clamp(bid_px - 2 * tick, lo, hi)
                orders.append({"side": "buy", "type": "limit", "price": self._rnd(px2), "qty": int(rem)})
        if aq > 0:
            orders.append({"side": "sell", "type": "limit", "price": self._rnd(ask_px), "qty": aq})
            rem = min(self.max_qty, room_sell - aq, base)
            if rem > 0:
                px2 = self._clamp(ask_px + 2 * tick, lo, hi)
                orders.append({"side": "sell", "type": "limit", "price": self._rnd(px2), "qty": int(rem)})

        return orders[: self.max_orders]
