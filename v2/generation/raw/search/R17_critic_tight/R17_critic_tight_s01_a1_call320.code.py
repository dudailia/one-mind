# Strategy: Inventory-skewed market maker that shades its quotes toward a blended order-book-imbalance and short-term trade-flow signal, crossing the spread on strong signals, oversized inventory, or after two idle steps so it keeps trading.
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
        self.ref_hist = []
        self.ref_cap = 300
        self.last_mid = None
        self.vol_ema = None

    # ---------- helpers ----------
    def _finite(self, x):
        try:
            return x is not None and math.isfinite(float(x))
        except Exception:
            return False

    def _rnd(self, px):
        return round(round(px / self.tick) * self.tick, 2)

    def _floor(self, px):
        return round(math.floor(px / self.tick + 1e-9) * self.tick, 2)

    def _ceil(self, px):
        return round(math.ceil(px / self.tick - 1e-9) * self.tick, 2)

    def _clip_qty(self, q):
        return int(max(0, min(self.max_qty, int(q))))

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0) or 0)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        tp = list(obs.get("trade_prices") or [])
        tv = list(obs.get("trade_volumes") or [])

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        if not self._finite(best_bid) and bids:
            best_bid = bids[0][0]
        if not self._finite(best_ask) and asks:
            best_ask = asks[0][0]
        has_bid = self._finite(best_bid)
        has_ask = self._finite(best_ask)

        mid = obs.get("mid")
        if not self._finite(mid):
            if has_bid and has_ask:
                mid = 0.5 * (float(best_bid) + float(best_ask))
            elif tp:
                mid = float(tp[-1])
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        mid = float(mid)
        if not has_bid:
            best_bid = mid - tick
        if not has_ask:
            best_ask = mid + tick
        best_bid = float(best_bid)
        best_ask = float(best_ask)
        spread = max(best_ask - best_bid, tick)

        # idle tracking
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # reference price approximation for the price band
        if tp:
            self.ref_hist.append(float(tp[-1]))
        else:
            self.ref_hist.append(mid)
        if len(self.ref_hist) > self.ref_cap:
            self.ref_hist = self.ref_hist[-self.ref_cap:]
        ref = float(np.mean(self.ref_hist)) if self.ref_hist else mid
        band_lo = ref * 0.956
        band_hi = ref * 1.044

        # volatility estimate (per-step abs mid change)
        if self.last_mid is not None:
            d = abs(mid - self.last_mid)
            self.vol_ema = d if self.vol_ema is None else 0.95 * self.vol_ema + 0.05 * d
        self.last_mid = mid
        vol = self.vol_ema if self.vol_ema is not None else tick

        # ---- signal: depth-weighted book imbalance ----
        bw = 0.0
        aw = 0.0
        for i, lvl in enumerate(bids[:5]):
            try:
                bw += float(lvl[1]) / (i + 1.0)
            except Exception:
                pass
        for i, lvl in enumerate(asks[:5]):
            try:
                aw += float(lvl[1]) / (i + 1.0)
            except Exception:
                pass
        imb = (bw - aw) / (bw + aw) if (bw + aw) > 0 else 0.0

        # ---- signal: recent signed trade flow ----
        flow = 0.0
        if tv:
            recent = np.array(tv[-12:], dtype=float)
            w = np.linspace(0.4, 1.0, len(recent))
            denom = float(np.sum(np.abs(recent) * w))
            if denom > 0:
                flow = float(np.sum(recent * w)) / denom

        signal = float(np.clip(0.6 * imb + 0.4 * flow, -1.0, 1.0))
        inv = pos / float(self.max_pos)

        orders = []
        room_buy = self.max_pos - pos
        room_sell = self.max_pos + pos

        # ---- aggressive component ----
        aggressive_side = None
        aggressive_qty = 0
        if abs(inv) > 0.8:
            aggressive_side = "sell" if pos > 0 else "buy"
            aggressive_qty = self._clip_qty(max(2, abs(pos) - int(0.6 * self.max_pos)))
        elif abs(signal) > 0.65:
            aggressive_side = "buy" if signal > 0 else "sell"
            aggressive_qty = self._clip_qty(2 + 4 * (abs(signal) - 0.65) / 0.35)
        elif self.idle >= 2:
            if abs(signal) > 0.1:
                aggressive_side = "buy" if signal > 0 else "sell"
            elif pos != 0:
                aggressive_side = "sell" if pos > 0 else "buy"
            else:
                last = tv[-1] if tv else 0
                if last > 0:
                    aggressive_side = "buy"
                elif last < 0:
                    aggressive_side = "sell"
                else:
                    aggressive_side = "buy" if np.random.rand() < 0.5 else "sell"
            aggressive_qty = self._clip_qty(2 + np.random.randint(0, 3))

        if aggressive_side == "buy" and room_buy <= 0:
            aggressive_side = None
        if aggressive_side == "sell" and room_sell <= 0:
            aggressive_side = None

        if aggressive_side is not None and aggressive_qty > 0:
            if aggressive_side == "buy":
                q = min(aggressive_qty, room_buy)
                px = min(self._ceil(best_ask), self._floor(band_hi))
                if q > 0 and px > 0:
                    orders.append({"side": "buy", "type": "limit", "price": px, "qty": int(q)})
                    room_buy -= q
            else:
                q = min(aggressive_qty, room_sell)
                px = max(self._floor(best_bid), self._ceil(band_lo))
                if q > 0 and px > 0:
                    orders.append({"side": "sell", "type": "limit", "price": px, "qty": int(q)})
                    room_sell -= q

        # ---- passive quoting around a skewed fair value ----
        edge_unit = max(spread, 2 * tick, 2.0 * vol)
        fair = mid + 0.5 * signal * spread - 1.5 * inv * edge_unit
        half = max(tick, 0.35 * spread, 0.8 * vol)

        bid_px = self._floor(fair - half)
        ask_px = self._ceil(fair + half)
        bid_px = min(bid_px, self._rnd(best_ask - tick))
        ask_px = max(ask_px, self._rnd(best_bid + tick))
        if ask_px <= bid_px:
            ask_px = self._rnd(bid_px + tick)
        bid_px = max(min(bid_px, self._floor(band_hi)), self._ceil(band_lo))
        ask_px = min(max(ask_px, self._ceil(band_lo)), self._floor(band_hi))

        base = self.max_qty
        bid_qty = self._clip_qty(round(base * (0.6 + 0.4 * signal) * (1.0 - max(0.0, inv))))
        ask_qty = self._clip_qty(round(base * (0.6 - 0.4 * signal) * (1.0 + min(0.0, inv))))
        bid_qty = max(1, bid_qty) if room_buy > 0 else 0
        ask_qty = max(1, ask_qty) if room_sell > 0 else 0
        bid_qty = min(bid_qty, room_buy)
        ask_qty = min(ask_qty, room_sell)

        if aggressive_side != "sell" and bid_qty > 0 and bid_px > 0:
            orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": int(bid_qty)})
            # second layer one tick deeper
            q2 = min(self._clip_qty(bid_qty // 2), room_buy - bid_qty)
            px2 = self._rnd(bid_px - tick)
            if q2 > 0 and px2 > 0 and px2 >= self._ceil(band_lo):
                orders.append({"side": "buy", "type": "limit", "price": px2, "qty": int(q2)})
        if aggressive_side != "buy" and ask_qty > 0 and ask_px > 0:
            orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": int(ask_qty)})
            q2 = min(self._clip_qty(ask_qty // 2), room_sell - ask_qty)
            px2 = self._rnd(ask_px + tick)
            if q2 > 0 and px2 <= self._floor(band_hi):
                orders.append({"side": "sell", "type": "limit", "price": px2, "qty": int(q2)})

        return orders[: self.max_orders]
