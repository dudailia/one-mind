# Strategy: Inventory-skewed market maker that quotes around a microprice/order-flow fair value, takes liquidity on strong signals, and forces a small trade whenever its position has not changed for two steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.last_pos = None
        self.last_change_step = 0
        self.ema_fast = None
        self.ema_slow = None
        self.vol = None
        self.prev_mid = None
        self.entry_ref = None
        self.orders = []
        self.room = {"buy": 0, "sell": 0}
        self.band_lo = 0.0
        self.band_hi = 1e18

    # ---------- helpers ----------
    def _rd(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, 2)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, 2)

    def _bad(self, x):
        if x is None:
            return True
        try:
            x = float(x)
        except Exception:
            return True
        return math.isnan(x) or math.isinf(x) or x <= 0

    def _add(self, side, typ, qty, price=None):
        if len(self.orders) >= self.max_orders:
            return
        qty = int(min(qty, self.max_qty))
        qty = min(qty, self.room[side])
        if qty <= 0:
            return
        o = {"side": side, "type": typ, "qty": qty}
        if typ == "limit":
            if price is None:
                return
            price = min(max(price, self.band_lo), self.band_hi)
            px = self._rd(price)
            if px <= 0:
                return
            o["price"] = px
        self.orders.append(o)
        self.room[side] -= qty

    def on_tick(self, obs: dict) -> list:
        try:
            return self._act(obs)
        except Exception:
            return []

    def _act(self, obs):
        tick = self.tick
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        mid = obs.get("mid")

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if bids:
            bb = float(bids[0][0])
        if asks:
            ba = float(asks[0][0])

        if self._bad(mid):
            if not self._bad(bb) and not self._bad(ba):
                mid = 0.5 * (float(bb) + float(ba))
            elif obs.get("trade_prices"):
                mid = float(obs["trade_prices"][-1])
            else:
                return []
        mid = float(mid)
        if self._bad(bb):
            bb = self._floor(mid - tick)
        if self._bad(ba):
            ba = self._ceil(mid + tick)
        bb = float(bb)
        ba = float(ba)
        if ba <= bb:
            ba = bb + tick
        spread = ba - bb

        # ---- position change tracking ----
        if self.last_pos is None:
            self.last_pos = pos
            self.last_change_step = step
        elif pos != self.last_pos:
            self.last_change_step = step
            self.last_pos = pos
        if pos == 0:
            self.entry_ref = None
        elif self.entry_ref is None:
            self.entry_ref = mid

        # ---- volatility / trend estimates ----
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
            self.vol = max(tick, spread * 0.5)
        else:
            self.ema_fast += 0.3 * (mid - self.ema_fast)
            self.ema_slow += 0.03 * (mid - self.ema_slow)
            if self.prev_mid is not None:
                self.vol = 0.97 * self.vol + 0.03 * abs(mid - self.prev_mid)
        self.prev_mid = mid
        vol = max(self.vol, tick * 0.5)

        # ---- book imbalance & microprice ----
        bq1 = float(bids[0][1]) if bids else 1.0
        aq1 = float(asks[0][1]) if asks else 1.0
        micro = (bb * aq1 + ba * bq1) / max(bq1 + aq1, 1e-9)
        B = sum(float(q) for _, q in bids[:3]) if bids else 0.0
        A = sum(float(q) for _, q in asks[:3]) if asks else 0.0
        imb = (B - A) / (B + A) if (B + A) > 0 else 0.0

        # ---- trade flow ----
        vols = obs.get("trade_volumes") or []
        flow = 0.0
        if vols:
            recent = np.asarray(vols[-15:], dtype=float)
            denom = np.sum(np.abs(recent))
            if denom > 0:
                w = np.linspace(0.5, 1.5, len(recent))
                flow = float(np.sum(recent * w) / np.sum(np.abs(recent) * w))

        # ---- reference price for band ----
        tps = obs.get("trade_prices") or []
        ref = float(np.mean(tps)) if tps else mid
        self.band_lo = ref * 0.956
        self.band_hi = ref * 1.044

        # ---- fair value ----
        unit = max(spread, 2 * tick, vol)
        signal = 0.45 * imb + 0.35 * flow
        fair = micro + signal * 0.5 * unit
        inv = pos / float(self.max_pos)
        skew = 0.9 * inv * unit
        res = fair - skew

        self.orders = []
        self.room = {
            "buy": max(0, self.max_pos - pos),
            "sell": max(0, self.max_pos + pos),
        }

        # ---- risk: stop-loss on large adverse inventory ----
        if self.entry_ref is not None and abs(pos) > 0.4 * self.max_pos:
            adverse = (self.entry_ref - mid) * (1.0 if pos > 0 else -1.0)
            if adverse > 12 * vol + 2 * spread:
                side = "sell" if pos > 0 else "buy"
                self._add(side, "market", min(self.max_qty, abs(pos)))
                self.entry_ref = mid

        # ---- aggressive taking on strong edge ----
        take_thr = 0.5 * spread + 0.25 * tick
        if res - ba > take_thr * 0.6 and signal > 0.35 and inv < 0.6:
            self._add("buy", "market", max(1, int(self.max_qty * 0.4)))
        elif bb - res > take_thr * 0.6 and signal < -0.35 and inv > -0.6:
            self._add("sell", "market", max(1, int(self.max_qty * 0.4)))

        # ---- forced activity: never go 3 steps without changing position ----
        took = any(o["type"] == "market" for o in self.orders)
        if not took and step - self.last_change_step >= 2:
            if abs(inv) > 0.5:
                side = "sell" if pos > 0 else "buy"
            elif abs(signal) > 0.05:
                side = "buy" if signal > 0 else "sell"
            elif pos != 0:
                side = "sell" if pos > 0 else "buy"
            else:
                side = "buy" if np.random.rand() < 0.5 else "sell"
            if side == "buy" and self.room["buy"] <= 0:
                side = "sell"
            if side == "sell" and self.room["sell"] <= 0:
                side = "buy"
            self._add(side, "market", 2)

        # ---- passive quotes ----
        half = max(0.5 * tick, 0.15 * unit)
        bid_target = self._floor(res - half)
        ask_target = self._ceil(res + half)

        if spread >= 3 * tick - 1e-9:
            bid_cap = bb + tick
            ask_floor = ba - tick
        else:
            bid_cap = bb
            ask_floor = ba
        bid_px = min(bid_target, bid_cap, ba - tick)
        ask_px = max(ask_target, ask_floor, bb + tick)
        bid_px = max(bid_px, bb - 3 * tick)
        ask_px = min(ask_px, ba + 3 * tick)
        if ask_px <= bid_px:
            ask_px = bid_px + tick

        base = self.max_qty
        bid_q = int(round(base * max(0.0, min(1.0, 1.0 - inv))))
        ask_q = int(round(base * max(0.0, min(1.0, 1.0 + inv))))
        bid_q = max(bid_q, 1) if inv < 0.9 else 0
        ask_q = max(ask_q, 1) if inv > -0.9 else 0

        self._add("buy", "limit", bid_q, bid_px)
        self._add("sell", "limit", ask_q, ask_px)
        self._add("buy", "limit", max(1, bid_q // 2) if bid_q else 0, bid_px - tick)
        self._add("sell", "limit", max(1, ask_q // 2) if ask_q else 0, ask_px + tick)

        return self.orders
