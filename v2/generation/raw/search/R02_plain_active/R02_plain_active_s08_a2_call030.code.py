# Strategy: Inventory-skewed market maker quoting around a microprice with an order-book and trade-flow signal, plus small market orders whenever its position has not changed for a step so it keeps trading actively.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.ref_hist = []
        self.ref_cap = 300
        self.last_pos = None
        self.idle = 0
        self.flow_ewma = 0.0
        self.last_mid = None
        self.vol_ewma = 0.0

    # ---------- helpers ----------
    def _ok(self, x):
        try:
            return x is not None and math.isfinite(float(x)) and float(x) > 0
        except Exception:
            return False

    def _rnd(self, px):
        return round(round(px / self.tick) * self.tick, 2)

    def _floor(self, px):
        return round(math.floor(px / self.tick + 1e-9) * self.tick, 2)

    def _ceil(self, px):
        return round(math.ceil(px / self.tick - 1e-9) * self.tick, 2)

    def _add(self, orders, caps, side, px, q):
        # caps: [buy_cap, sell_cap], mutated in place
        if len(orders) >= self.max_orders or px <= 0:
            return
        q = int(q)
        if side == "buy":
            q = min(q, caps[0], self.max_qty)
            if q <= 0:
                return
            caps[0] -= q
        else:
            q = min(q, caps[1], self.max_qty)
            if q <= 0:
                return
            caps[1] -= q
        orders.append({"side": side, "type": "limit", "price": float(px), "qty": int(q)})

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0) or 0)
        bids = list(obs.get("bids") or [])
        asks = list(obs.get("asks") or [])
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")

        if not self._ok(bb) and bids:
            bb = bids[0][0]
        if not self._ok(ba) and asks:
            ba = asks[0][0]
        if not self._ok(mid) and self._ok(bb) and self._ok(ba):
            mid = 0.5 * (float(bb) + float(ba))

        # idle tracking
        if self.last_pos is None or pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        if not (self._ok(bb) and self._ok(ba) and self._ok(mid)):
            return []
        bb, ba, mid = float(bb), float(ba), float(mid)
        if ba <= bb:
            return []
        spread = ba - bb
        spread_ticks = max(1, int(round(spread / tick)))

        # reference price approximation (for the price band)
        tps = obs.get("trade_prices") or []
        self.ref_hist.append(float(tps[-1]) if tps and self._ok(tps[-1]) else mid)
        if len(self.ref_hist) > self.ref_cap:
            self.ref_hist = self.ref_hist[-self.ref_cap:]
        ref = sum(self.ref_hist) / len(self.ref_hist)
        band_lo = ref * 0.955
        band_hi = ref * 1.045

        # volatility estimate
        if self.last_mid is not None:
            r = abs(mid - self.last_mid)
            self.vol_ewma = 0.95 * self.vol_ewma + 0.05 * r
        self.last_mid = mid

        # book imbalance (top 3 levels)
        bqs = sum(float(q) for _, q in bids[:3]) if bids else 0.0
        aqs = sum(float(q) for _, q in asks[:3]) if asks else 0.0
        imb = (bqs - aqs) / (bqs + aqs) if (bqs + aqs) > 0 else 0.0

        # microprice from top level
        b1 = float(bids[0][1]) if bids else 1.0
        a1 = float(asks[0][1]) if asks else 1.0
        micro = (bb * a1 + ba * b1) / (a1 + b1) if (a1 + b1) > 0 else mid

        # trade-flow signal
        tv = obs.get("trade_volumes") or []
        recent = [float(v) for v in tv[-10:]] if tv else []
        absum = sum(abs(v) for v in recent)
        flow = sum(recent) / absum if absum > 0 else 0.0
        self.flow_ewma = 0.8 * self.flow_ewma + 0.2 * flow

        signal = 0.5 * imb + 0.5 * self.flow_ewma  # in [-1, 1]
        inv = pos / float(self.max_pos)              # in [-1, 1]

        fair = micro + 0.5 * signal * spread - 1.5 * inv * max(spread, tick * 2)

        orders = []
        caps = [max(0, self.max_pos - pos), max(0, self.max_pos + pos)]

        # --- hard risk control / idle breaker via market orders ---
        mkt_side, mkt_qty = None, 0
        if abs(pos) >= int(0.8 * self.max_pos):
            mkt_side = "sell" if pos > 0 else "buy"
            mkt_qty = min(self.max_qty, abs(pos) - int(0.6 * self.max_pos))
        elif self.idle >= 1:
            if abs(pos) > 0.3 * self.max_pos:
                mkt_side = "sell" if pos > 0 else "buy"
            elif signal > 0.05:
                mkt_side = "buy"
            elif signal < -0.05:
                mkt_side = "sell"
            else:
                mkt_side = "sell" if pos > 0 else "buy"
            mkt_qty = 2 if abs(pos) <= 0.3 * self.max_pos else 4

        if mkt_side == "buy":
            q = min(mkt_qty, caps[0], self.max_qty)
            if q > 0 and ba <= band_hi:
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
                caps[0] -= q
        elif mkt_side == "sell":
            q = min(mkt_qty, caps[1], self.max_qty)
            if q > 0 and bb >= band_lo:
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                caps[1] -= q

        # --- passive quotes ---
        half = max(tick, 0.5 * spread * 0.6, self.vol_ewma * 0.5)
        bid_px = self._floor(fair - half)
        ask_px = self._ceil(fair + half)

        # improve inside wide spreads, never cross
        inside_bid = bb + tick if spread_ticks > 2 else bb
        inside_ask = ba - tick if spread_ticks > 2 else ba
        bid_px = min(bid_px, self._rnd(inside_bid), self._rnd(ba - tick))
        ask_px = max(ask_px, self._rnd(inside_ask), self._rnd(bb + tick))
        # don't quote too far away (stay competitive)
        bid_px = max(bid_px, self._rnd(bb - 3 * tick))
        ask_px = min(ask_px, self._rnd(ba + 3 * tick))
        if ask_px <= bid_px:
            ask_px = self._rnd(bid_px + tick)

        bid_px = min(max(bid_px, self._ceil(band_lo)), self._floor(band_hi))
        ask_px = min(max(ask_px, self._ceil(band_lo)), self._floor(band_hi))
        if bid_px >= ba:
            bid_px = self._rnd(ba - tick)
        if ask_px <= bb:
            ask_px = self._rnd(bb + tick)

        # sizes skewed by inventory
        base = self.max_qty
        bq1 = int(round(base * max(0.0, 1.0 - max(0.0, inv) * 1.2)))
        aq1 = int(round(base * max(0.0, 1.0 + min(0.0, inv) * 1.2)))
        bq1 = max(1, bq1) if inv < 0.9 else 0
        aq1 = max(1, aq1) if inv > -0.9 else 0

        self._add(orders, caps, "buy", bid_px, bq1)
        self._add(orders, caps, "sell", ask_px, aq1)

        # second layer deeper in the book
        self._add(orders, caps, "buy", self._rnd(bid_px - 2 * tick),
                  max(1, bq1 // 2) if bq1 > 0 else 0)
        self._add(orders, caps, "sell", self._rnd(ask_px + 2 * tick),
                  max(1, aq1 // 2) if aq1 > 0 else 0)

        return orders
