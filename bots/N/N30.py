import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = max(1, int(params.get("max_order_qty", 10)))
        self.max_orders = max(1, int(params.get("max_orders_per_tick", 10)))

        self.last_mid = None
        self.vol = None          # EMA of |mid change|
        self.spread_ema = None   # EMA of quoted spread
        self.ret_ema = 0.0       # EMA of signed mid changes (short-term drift)
        self.last_pos = 0
        self.adverse = 0.0       # EMA of post-fill adverse movement (in ticks)
        self.fill_mid = None
        self.fill_side = 0
        self.fill_age = 0

    # ---------- helpers ----------
    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, 8)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, 8)

    def _rnd(self, p):
        return round(round(p / self.tick) * self.tick, 8)

    @staticmethod
    def _ok(x):
        try:
            return x is not None and math.isfinite(float(x))
        except Exception:
            return False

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
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")

        if not (self._ok(bb) and self._ok(ba)) or bb <= 0 or ba <= 0 or ba <= bb:
            # Book is broken or one-sided: do nothing but try to unwind passively if possible.
            self.last_pos = pos
            return []
        bb = float(bb)
        ba = float(ba)
        if not self._ok(mid):
            mid = 0.5 * (bb + ba)
        mid = float(mid)
        spread = ba - bb

        # ---------- state updates ----------
        if self.last_mid is None:
            self.last_mid = mid
            self.vol = max(spread * 0.5, tick)
            self.spread_ema = spread
        dmid = mid - self.last_mid
        self.vol = 0.95 * self.vol + 0.05 * abs(dmid)
        self.vol = max(self.vol, 0.25 * tick)
        self.spread_ema = 0.95 * self.spread_ema + 0.05 * spread
        self.ret_ema = 0.9 * self.ret_ema + 0.1 * dmid
        self.last_mid = mid

        # Adverse selection tracking: how does mid move against us after we get filled?
        if self.fill_side != 0:
            self.fill_age += 1
            if self.fill_age >= 5:
                move = (mid - self.fill_mid) * self.fill_side / tick  # positive = favorable
                self.adverse = 0.9 * self.adverse + 0.1 * max(0.0, -move)
                self.fill_side = 0
        dpos = pos - self.last_pos
        if dpos != 0 and self.fill_side == 0:
            self.fill_side = 1 if dpos > 0 else -1
            self.fill_mid = mid
            self.fill_age = 0
        self.last_pos = pos

        # ---------- signals ----------
        # Microprice from top of book
        try:
            bq1 = float(bids[0][1]) if bids else 0.0
            aq1 = float(asks[0][1]) if asks else 0.0
        except Exception:
            bq1 = aq1 = 0.0
        if bq1 + aq1 > 0:
            micro = (bb * aq1 + ba * bq1) / (bq1 + aq1)
        else:
            micro = mid

        # Depth imbalance over visible levels (distance-weighted)
        wb = wa = 0.0
        for i, lvl in enumerate(bids[:5]):
            try:
                wb += float(lvl[1]) / (1.0 + i)
            except Exception:
                pass
        for i, lvl in enumerate(asks[:5]):
            try:
                wa += float(lvl[1]) / (1.0 + i)
            except Exception:
                pass
        depth_imb = (wb - wa) / (wb + wa) if (wb + wa) > 0 else 0.0

        # Trade flow imbalance (recent, recency-weighted)
        tv = obs.get("trade_volumes") or []
        flow = 0.0
        if len(tv) > 0:
            arr = np.asarray(tv[-30:], dtype=float)
            arr = arr[np.isfinite(arr)]
            if arr.size > 0:
                w = np.linspace(0.3, 1.0, arr.size)
                denom = float(np.sum(np.abs(arr) * w))
                if denom > 0:
                    flow = float(np.sum(arr * w)) / denom

        scale = max(spread, 2.0 * self.vol, tick)
        fair = micro
        fair += 0.20 * depth_imb * scale
        fair += 0.25 * flow * scale
        # Light drift component, clipped
        drift = max(-scale, min(scale, self.ret_ema * 2.0))
        fair += 0.3 * drift

        signal = fair - mid  # signed edge estimate (before inventory)

        # ---------- inventory skew ----------
        inv = pos / float(self.max_pos) if self.max_pos > 0 else 0.0
        skew_unit = max(spread, 2.0 * self.vol, 2.0 * tick)
        fair_q = fair - 1.2 * inv * skew_unit - 0.8 * (inv ** 3) * skew_unit

        # ---------- quote width ----------
        adverse_ticks = min(self.adverse, 5.0)
        h = max(tick, 0.4 * spread, 1.0 * self.vol) + 0.3 * adverse_ticks * tick
        # Widen if volatility is spiking relative to typical spread
        if self.vol > 2.0 * max(self.spread_ema, tick):
            h *= 1.5

        bid_px = self._floor(fair_q - h)
        ask_px = self._ceil(fair_q + h)

        # Stay passive: never cross the book with quoting orders
        bid_px = min(bid_px, self._rnd(ba - tick))
        ask_px = max(ask_px, self._rnd(bb + tick))
        # Don't sit absurdly far; at worst join a few ticks behind touch
        far = max(5 * tick, 4.0 * self.vol)
        bid_px = max(bid_px, self._floor(bb - far))
        ask_px = min(ask_px, self._ceil(ba + far))
        if bid_px >= ask_px:
            if inv > 0:
                bid_px = self._rnd(ask_px - tick)
            else:
                ask_px = self._rnd(bid_px + tick)
        if bid_px <= 0:
            bid_px = None
        if ask_px <= 0:
            ask_px = None

        # ---------- sizing ----------
        buy_cap = max(0, self.max_pos - pos)
        sell_cap = max(0, self.max_pos + pos)

        buy_factor = max(0.0, 1.0 - max(0.0, inv) * 1.1)
        sell_factor = max(0.0, 1.0 - max(0.0, -inv) * 1.1)
        # Lean size with signal
        sig_n = max(-1.0, min(1.0, signal / scale))
        buy_factor *= (1.0 + 0.3 * sig_n)
        sell_factor *= (1.0 - 0.3 * sig_n)

        orders = []

        # ---------- inventory emergency unwind / strong-signal take ----------
        hard = 0.85 * self.max_pos
        if pos >= hard and signal <= 0:
            q = min(self.max_qty, pos - int(0.6 * self.max_pos), sell_cap)
            if q > 0:
                orders.append({"side": "sell", "type": "limit", "price": self._rnd(bb), "qty": int(q)})
                sell_cap -= q
        elif pos <= -hard and signal >= 0:
            q = min(self.max_qty, -pos - int(0.6 * self.max_pos), buy_cap)
            if q > 0:
                orders.append({"side": "buy", "type": "limit", "price": self._rnd(ba), "qty": int(q)})
                buy_cap -= q
        else:
            # Take liquidity only when the edge clearly exceeds the half-spread cost
            take_thr = 0.5 * spread + max(tick, 0.5 * self.vol) + adverse_ticks * 0.2 * tick
            if fair_q - ba > take_thr and buy_cap > 0 and pos < 0.5 * self.max_pos:
                q = min(max(1, self.max_qty // 2), buy_cap)
                orders.append({"side": "buy", "type": "limit", "price": self._rnd(ba), "qty": int(q)})
                buy_cap -= q
            elif bb - fair_q > take_thr and sell_cap > 0 and pos > -0.5 * self.max_pos:
                q = min(max(1, self.max_qty // 2), sell_cap)
                orders.append({"side": "sell", "type": "limit", "price": self._rnd(bb), "qty": int(q)})
                sell_cap -= q

        # ---------- layered passive quotes ----------
        step = max(tick, self._rnd(max(self.vol, 0.5 * spread)))
        layers = [(0.0, 1.0), (1.0, 0.7), (2.5, 0.5)]
        room = self.max_orders - len(orders)
        per_side = max(1, min(len(layers), room // 2)) if room >= 2 else 0

        buy_orders = []
        sell_orders = []
        if bid_px is not None and per_side > 0:
            for off, frac in layers[:per_side]:
                if buy_cap <= 0:
                    break
                q = int(round(self.max_qty * frac * buy_factor))
                q = min(q, self.max_qty, buy_cap)
                if q <= 0:
                    continue
                px = self._rnd(bid_px - off * step)
                if px <= 0:
                    continue
                buy_orders.append({"side": "buy", "type": "limit", "price": px, "qty": int(q)})
                buy_cap -= q
        if ask_px is not None and per_side > 0:
            for off, frac in layers[:per_side]:
                if sell_cap <= 0:
                    break
                q = int(round(self.max_qty * frac * sell_factor))
                q = min(q, self.max_qty, sell_cap)
                if q <= 0:
                    continue
                px = self._rnd(ask_px + off * step)
                sell_orders.append({"side": "sell", "type": "limit", "price": px, "qty": int(q)})
                sell_cap -= q

        # Interleave so the most important (inner) quotes survive any truncation
        for i in range(max(len(buy_orders), len(sell_orders))):
            if i < len(buy_orders):
                orders.append(buy_orders[i])
            if i < len(sell_orders):
                orders.append(sell_orders[i])

        # Final sanitation
        out = []
        for o in orders[: self.max_orders]:
            q = int(o.get("qty", 0))
            if q <= 0:
                continue
            o["qty"] = min(q, self.max_qty)
            if o["type"] == "limit":
                p = o.get("price")
                if not self._ok(p) or p <= 0:
                    continue
                o["price"] = float(round(p, 2))
            out.append(o)
        return out
