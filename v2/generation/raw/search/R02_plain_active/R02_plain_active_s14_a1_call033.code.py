# Strategy: Inventory-skewed market maker that quotes around a microprice/order-flow fair value, takes liquidity when the predicted edge beats the half-spread, and forces small trades so it never stays idle.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.ref_hist = []
        self.last_pos = 0
        self.last_change_step = 0
        self.vol = None
        self.base_size = 5

    # ---------- helpers ----------
    def _valid(self, x):
        try:
            return x is not None and math.isfinite(float(x))
        except Exception:
            return False

    def _floor_px(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, 2)

    def _ceil_px(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, 2)

    def _split(self, side, otype, qty, price=None):
        out = []
        qty = int(qty)
        while qty > 0:
            q = min(qty, self.max_qty)
            o = {"side": side, "type": otype, "qty": int(q)}
            if otype == "limit":
                o["price"] = float(price)
            out.append(o)
            qty -= q
        return out

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        mid = obs.get("mid")
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")

        if not self._valid(mid):
            if self._valid(best_bid) and self._valid(best_ask):
                mid = 0.5 * (float(best_bid) + float(best_ask))
            elif self.mids:
                mid = self.mids[-1]
            else:
                return []
        mid = float(mid)
        if not self._valid(best_bid):
            best_bid = mid - tick
        if not self._valid(best_ask):
            best_ask = mid + tick
        best_bid = float(best_bid)
        best_ask = float(best_ask)
        if best_ask <= best_bid:
            best_bid = self._floor_px(mid - tick / 2)
            best_ask = best_bid + tick
        spread = max(best_ask - best_bid, tick)

        # ---- activity tracking ----
        if pos != self.last_pos:
            self.last_change_step = step
            self.last_pos = pos
        idle = step - self.last_change_step

        # ---- history / volatility ----
        if self.mids:
            d = abs(mid - self.mids[-1])
            self.vol = d if self.vol is None else 0.95 * self.vol + 0.05 * d
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]
        vol = self.vol if self.vol is not None else tick

        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        if tp and self._valid(tp[-1]):
            self.ref_hist.append(float(tp[-1]))
        else:
            self.ref_hist.append(mid)
        if len(self.ref_hist) > 300:
            self.ref_hist = self.ref_hist[-300:]
        ref = float(np.mean(self.ref_hist))
        band_lo = ref * 0.953
        band_hi = ref * 1.047

        # ---- signals ----
        def qty_at(levels, i):
            try:
                return float(levels[i][1])
            except Exception:
                return 0.0

        bq1 = qty_at(bids, 0)
        aq1 = qty_at(asks, 0)
        bq3 = sum(qty_at(bids, i) for i in range(min(3, len(bids))))
        aq3 = sum(qty_at(asks, i) for i in range(min(3, len(asks))))
        imb3 = (bq3 - aq3) / (bq3 + aq3) if (bq3 + aq3) > 0 else 0.0
        if bq1 + aq1 > 0:
            micro = (best_bid * aq1 + best_ask * bq1) / (bq1 + aq1)
        else:
            micro = mid

        flow = 0.0
        if tv:
            recent = [float(v) for v in tv[-12:] if self._valid(v)]
            tot = sum(abs(v) for v in recent)
            if tot > 0:
                flow = sum(recent) / tot

        # short-term mean reversion of mid vs its recent average (small weight)
        mr = 0.0
        if len(self.mids) >= 20:
            m20 = float(np.mean(self.mids[-20:]))
            mr = -(mid - m20) * 0.15

        fair = mid + 0.8 * (micro - mid) + spread * (0.25 * imb3 + 0.2 * flow) + mr
        edge = fair - mid

        # ---- reservation price with inventory skew ----
        inv = pos / float(self.max_pos)
        skew_unit = max(spread, 2 * tick, 2.0 * vol) * 1.5
        res = fair - inv * skew_unit
        half = max(0.45 * spread, tick, 0.8 * vol)

        orders = []
        took = False
        room_buy = self.max_pos - pos
        room_sell = self.max_pos + pos

        # ---- hard inventory control ----
        if pos > 0.8 * self.max_pos:
            q = min(self.max_qty, pos - int(0.5 * self.max_pos))
            if q > 0:
                orders += self._split("sell", "market", q)
                room_sell -= q
                took = True
        elif pos < -0.8 * self.max_pos:
            q = min(self.max_qty, -pos - int(0.5 * self.max_pos))
            if q > 0:
                orders += self._split("buy", "market", q)
                room_buy -= q
                took = True

        # ---- signal-driven taking ----
        if not took:
            thresh = 0.5 * spread + 0.5 * tick
            if edge > thresh and room_buy > 0 and pos < 0.6 * self.max_pos:
                q = min(self.base_size, room_buy)
                orders += self._split("buy", "market", q)
                room_buy -= q
                took = True
            elif edge < -thresh and room_sell > 0 and pos > -0.6 * self.max_pos:
                q = min(self.base_size, room_sell)
                orders += self._split("sell", "market", q)
                room_sell -= q
                took = True

        # ---- anti-idle: force a small trade if position hasn't moved ----
        if not took and idle >= 2:
            if abs(edge) > 0.1 * tick:
                d = 1 if edge > 0 else -1
            elif pos != 0:
                d = -1 if pos > 0 else 1
            else:
                d = 1 if imb3 >= 0 else -1
            # prefer reducing inventory when it's large
            if abs(pos) > 0.4 * self.max_pos:
                d = -1 if pos > 0 else 1
            q = 2
            if d > 0 and room_buy < q:
                d = -1
            if d < 0 and room_sell < q:
                d = 1
            if d > 0 and room_buy >= q:
                orders += self._split("buy", "market", q)
                room_buy -= q
            elif d < 0 and room_sell >= q:
                orders += self._split("sell", "market", q)
                room_sell -= q

        # ---- passive quotes ----
        improve = spread >= 3 * tick - 1e-9
        bid_cap = best_bid + tick if improve else best_bid
        ask_floor = best_ask - tick if improve else best_ask

        bid_px = min(self._floor_px(res - half), self._floor_px(bid_cap))
        ask_px = max(self._ceil_px(res + half), self._ceil_px(ask_floor))
        bid_px = min(bid_px, self._floor_px(best_ask - tick))
        ask_px = max(ask_px, self._ceil_px(best_bid + tick))
        if bid_px >= ask_px:
            bid_px = self._floor_px(ask_px - tick)

        bid_px = min(max(bid_px, self._ceil_px(band_lo)), self._floor_px(band_hi))
        ask_px = max(min(ask_px, self._floor_px(band_hi)), self._ceil_px(band_lo))

        size_scale = 1.0 + abs(inv)
        bid_size = self.base_size * (1.0 - inv) if inv > 0 else self.base_size * size_scale
        ask_size = self.base_size * (1.0 + inv) if inv < 0 else self.base_size * size_scale
        bid_size = int(max(0, min(round(bid_size), room_buy, 2 * self.max_qty)))
        ask_size = int(max(0, min(round(ask_size), room_sell, 2 * self.max_qty)))

        if bid_size > 0 and bid_px > 0:
            orders += self._split("buy", "limit", bid_size, bid_px)
        if ask_size > 0 and ask_px > 0:
            orders += self._split("sell", "limit", ask_size, ask_px)

        return orders[: self.max_orders]
