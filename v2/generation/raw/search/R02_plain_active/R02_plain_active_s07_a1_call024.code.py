# Strategy: Inventory-skewed market maker that quotes around a book-imbalance and trade-flow adjusted fair price, with small market orders to keep trading active and to cap inventory risk.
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
        self.mids = []
        self.prev_mid = None
        self.vol = None
        self.flip = 1
        self.last_mid_valid = 100.0

    # ---------- helpers ----------
    def _ok(self, x):
        try:
            return x is not None and math.isfinite(float(x)) and float(x) > 0
        except Exception:
            return False

    def _px(self, x):
        n = int(round(x / self.tick))
        return round(n * self.tick, 8)

    def _floor_px(self, x):
        n = int(math.floor(x / self.tick + 1e-9))
        return round(n * self.tick, 8)

    def _ceil_px(self, x):
        n = int(math.ceil(x / self.tick - 1e-9))
        return round(n * self.tick, 8)

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0) or 0)

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")
        if not self._ok(mid):
            if self._ok(bb) and self._ok(ba):
                mid = 0.5 * (float(bb) + float(ba))
            else:
                mid = self.last_mid_valid
        mid = float(mid)
        self.last_mid_valid = mid
        if not self._ok(bb):
            bb = mid - tick
        if not self._ok(ba):
            ba = mid + tick
        bb = float(bb)
        ba = float(ba)
        if ba <= bb:
            bb = self._floor_px(mid - tick / 2)
            ba = bb + tick
        spread = ba - bb
        spread_ticks = max(1, int(round(spread / tick)))

        # Reference price estimate (for band)
        self.mids.append(mid)
        if len(self.mids) > 300:
            self.mids.pop(0)
        tp = obs.get("trade_prices") or []
        ref = float(np.mean(self.mids))
        if len(tp) > 0:
            try:
                ref = 0.5 * ref + 0.5 * float(np.mean(np.asarray(tp[-50:], dtype=float)))
            except Exception:
                pass
        band_lo = ref * 0.956
        band_hi = ref * 1.044

        # Volatility estimate (EMA of abs mid change)
        if self.prev_mid is not None:
            d = abs(mid - self.prev_mid)
            self.vol = d if self.vol is None else 0.95 * self.vol + 0.05 * d
        self.prev_mid = mid
        vol = self.vol if self.vol is not None else tick

        # Book imbalance (top 3 levels, weighted)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        w = [1.0, 0.6, 0.35]
        bq = 0.0
        aq = 0.0
        for i in range(min(3, len(bids))):
            try:
                bq += w[i] * float(bids[i][1])
            except Exception:
                pass
        for i in range(min(3, len(asks))):
            try:
                aq += w[i] * float(asks[i][1])
            except Exception:
                pass
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        # Trade flow (recent signed volume)
        tv = obs.get("trade_volumes") or []
        flow = 0.0
        if len(tv) > 0:
            arr = np.asarray(tv[-20:], dtype=float)
            denom = float(np.sum(np.abs(arr)))
            if denom > 0:
                flow = float(np.sum(arr)) / denom

        signal = 0.6 * imb + 0.4 * flow  # in [-1, 1]

        # Inventory skew
        inv = pos / float(self.max_pos)
        skew_ticks = max(2.0, 2.0 * vol / tick)
        shift = signal * 0.5 * spread_ticks - inv * skew_ticks  # in ticks
        shift_i = int(round(shift))

        # Base quotes: join or improve by one tick when spread is wide
        if spread_ticks > 2:
            base_bid = bb + tick
            base_ask = ba - tick
        else:
            base_bid = bb
            base_ask = ba

        bid_px = base_bid + shift_i * tick
        ask_px = base_ask + shift_i * tick
        # Stay passive
        bid_px = min(bid_px, ba - tick)
        ask_px = max(ask_px, bb + tick)
        if ask_px <= bid_px:
            ask_px = bid_px + tick
        # Band clip
        bid_px = min(max(bid_px, band_lo), band_hi)
        ask_px = min(max(ask_px, band_lo), band_hi)
        bid_px = self._floor_px(bid_px)
        ask_px = self._ceil_px(ask_px)
        if ask_px <= bid_px:
            ask_px = round(bid_px + tick, 8)

        orders = []
        room_buy = self.max_pos - pos
        room_sell = self.max_pos + pos

        # Sizes shrink on the side that adds to inventory
        buy_qty = int(round(self.max_qty * (1.0 - max(0.0, inv))))
        sell_qty = int(round(self.max_qty * (1.0 + min(0.0, inv))))
        buy_qty = max(0, min(buy_qty, room_buy, self.max_qty))
        sell_qty = max(0, min(sell_qty, room_sell, self.max_qty))
        if room_buy > 0 and buy_qty == 0 and inv < 0.9:
            buy_qty = 1
        if room_sell > 0 and sell_qty == 0 and inv > -0.9:
            sell_qty = 1

        # Market orders: forced activity / inventory control / strong signal
        mkt_side = None
        mkt_qty = 0
        if abs(pos) > 0.75 * self.max_pos:
            mkt_side = "sell" if pos > 0 else "buy"
            mkt_qty = min(5, abs(pos) - int(0.6 * self.max_pos))
        elif abs(signal) > 0.65 and spread_ticks <= 1:
            side = "buy" if signal > 0 else "sell"
            if (side == "buy" and inv < 0.4) or (side == "sell" and inv > -0.4):
                mkt_side = side
                mkt_qty = 3
        elif self.idle >= 2:
            if abs(signal) > 0.15:
                side = "buy" if signal > 0 else "sell"
            elif pos != 0:
                side = "sell" if pos > 0 else "buy"
            else:
                side = "buy" if self.flip > 0 else "sell"
                self.flip = -self.flip
            # Don't add to a large inventory when forcing activity
            if side == "buy" and inv > 0.5:
                side = "sell"
            elif side == "sell" and inv < -0.5:
                side = "buy"
            mkt_side = side
            mkt_qty = 2

        if mkt_side is not None and mkt_qty > 0:
            room = room_buy if mkt_side == "buy" else room_sell
            q = int(min(mkt_qty, self.max_qty, room))
            if q > 0:
                orders.append({"side": mkt_side, "type": "market", "qty": q})
                if mkt_side == "buy":
                    room_buy -= q
                    buy_qty = min(buy_qty, max(0, room_buy))
                else:
                    room_sell -= q
                    sell_qty = min(sell_qty, max(0, room_sell))

        # Primary quotes
        if buy_qty > 0:
            orders.append({"side": "buy", "type": "limit", "price": float(bid_px), "qty": int(buy_qty)})
        if sell_qty > 0:
            orders.append({"side": "sell", "type": "limit", "price": float(ask_px), "qty": int(sell_qty)})

        # Second, deeper layer for extra capture on larger moves
        deep = max(2, int(round(1.5 * vol / tick)) + 1)
        b2 = self._floor_px(min(max(bid_px - deep * tick, band_lo), band_hi))
        a2 = self._ceil_px(min(max(ask_px + deep * tick, band_lo), band_hi))
        b2_qty = max(0, min(self.max_qty // 2, room_buy - buy_qty))
        a2_qty = max(0, min(self.max_qty // 2, room_sell - sell_qty))
        if inv > 0.3:
            b2_qty = 0
        if inv < -0.3:
            a2_qty = 0
        if b2_qty > 0 and b2 < bid_px:
            orders.append({"side": "buy", "type": "limit", "price": float(b2), "qty": int(b2_qty)})
        if a2_qty > 0 and a2 > ask_px:
            orders.append({"side": "sell", "type": "limit", "price": float(a2), "qty": int(a2_qty)})

        return orders[: self.max_orders]
