import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = max(1, int(params.get("max_order_qty", 10)))
        self.max_orders = max(1, int(params.get("max_orders_per_tick", 10)))

        self.prev_mid = None
        self.var_fast = None
        self.var_slow = None
        self.prev_pos = 0
        self.last_bid_px = None
        self.last_ask_px = None
        self.fills = []          # (step, side, price, qty) awaiting markout evaluation
        self.markout = 0.0       # EWMA markout per share, in ticks
        self.markout_n = 0
        self.horizon = 10        # steps after a fill to measure adverse selection

    # ---------------------------------------------------------------- helpers
    def _num(self, x):
        try:
            v = float(x)
        except Exception:
            return None
        if not math.isfinite(v) or v <= 0:
            return None
        return v

    def _depth(self, levels, n=3):
        w = (1.0, 0.5, 0.25, 0.125, 0.0625)
        tot = 0.0
        for i, lv in enumerate(levels[:n]):
            try:
                q = float(lv[1])
            except Exception:
                continue
            if math.isfinite(q) and q > 0:
                tot += w[i] * q
        return tot

    def _qty0(self, levels):
        if not levels:
            return 0.0
        try:
            q = float(levels[0][1])
            return q if (math.isfinite(q) and q > 0) else 0.0
        except Exception:
            return 0.0

    def _px(self, n):
        return round(n * self.tick, 8)

    # ------------------------------------------------------------------- main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        t = self.tick
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        bids = list(obs.get("bids") or [])
        asks = list(obs.get("asks") or [])

        bb = self._num(obs.get("best_bid"))
        ba = self._num(obs.get("best_ask"))
        if bb is None and bids:
            bb = self._num(bids[0][0])
        if ba is None and asks:
            ba = self._num(asks[0][0])
        mid = self._num(obs.get("mid"))

        if bb is None and ba is None:
            if mid is None:
                mid = self.prev_mid
            if mid is None:
                self.prev_pos = pos
                return []
            bb, ba = mid - 5 * t, mid + 5 * t
        elif bb is None:
            bb = ba - 5 * t
        elif ba is None:
            ba = bb + 5 * t
        if ba < bb:
            bb, ba = ba, bb
        if ba - bb < t * 0.5:
            ba = bb + t
        if mid is None or not (bb - 1e-9 <= mid <= ba + 1e-9):
            mid = 0.5 * (bb + ba)

        bb_n = int(round(bb / t))
        ba_n = int(round(ba / t))
        if ba_n <= bb_n:
            ba_n = bb_n + 1
        spread_n = ba_n - bb_n
        half = 0.5 * (ba - bb)

        # ------------------------------------------------------- volatility
        if self.prev_mid is None or self.var_fast is None:
            init = max(t * t, half * half * 0.25)
            self.var_fast = init
            self.var_slow = init
        else:
            dm = mid - self.prev_mid
            d2 = min(dm * dm, 400.0 * self.var_slow + 1e-12)  # clip outliers
            self.var_fast = 0.94 * self.var_fast + 0.06 * d2
            self.var_slow = 0.995 * self.var_slow + 0.005 * d2
        sigma = math.sqrt(max(self.var_fast, 1e-12))
        sigma_slow = math.sqrt(max(self.var_slow, 1e-12))
        vol_ratio = min(3.0, max(0.5, sigma / max(sigma_slow, 1e-9)))

        # ---------------------------------------------------------- signals
        bq1 = self._qty0(bids)
        aq1 = self._qty0(asks)
        if bq1 + aq1 > 0:
            micro = (ba * bq1 + bb * aq1) / (bq1 + aq1)
        else:
            micro = mid
        bd = self._depth(bids)
        ad = self._depth(asks)
        imb = (bd - ad) / (bd + ad) if (bd + ad) > 0 else 0.0

        flow = 0.0
        tv = obs.get("trade_volumes") or []
        if tv:
            recent = tv[-20:]
            n = len(recent)
            num = 0.0
            den = 0.0
            for i, v in enumerate(recent):
                try:
                    fv = float(v)
                except Exception:
                    continue
                if not math.isfinite(fv):
                    continue
                w = 0.85 ** (n - 1 - i)
                num += w * fv
                den += w * abs(fv)
            if den > 0:
                flow = num / den

        signal = 0.6 * (micro - mid) + 0.15 * imb * half + 0.2 * flow * max(half, sigma)
        fair = mid + signal

        # ------------------------------------------- adverse-selection tracking
        delta = pos - self.prev_pos
        if delta > 0 and self.last_bid_px is not None:
            self.fills.append((step, 1, self.last_bid_px, delta))
        elif delta < 0 and self.last_ask_px is not None:
            self.fills.append((step, -1, self.last_ask_px, -delta))
        if len(self.fills) > 300:
            self.fills = self.fills[-300:]
        keep = []
        for f in self.fills:
            if step - f[0] >= self.horizon:
                mk = f[1] * (mid - f[2]) / t
                mk = max(-20.0, min(20.0, mk))
                a = 0.08 if self.markout_n > 10 else 0.25
                self.markout = (1 - a) * self.markout + a * mk
                self.markout_n += 1
            else:
                keep.append(f)
        self.fills = keep
        extra_ticks = min(5.0, max(0.0, -0.7 * self.markout))

        # ------------------------------------------------------------ quoting
        q = pos / float(self.max_pos) if self.max_pos > 0 else 0.0
        hs = max(t, 0.75 * sigma * vol_ratio) + extra_ticks * t
        skew = q * (hs + max(2 * t, 2.0 * sigma))
        res = fair - skew

        bid_n = int(math.floor((res - hs) / t + 1e-9))
        ask_n = int(math.ceil((res + hs) / t - 1e-9))

        # never cross; improve the touch by at most one tick
        bid_n = min(bid_n, bb_n + 1, ba_n - 1)
        ask_n = max(ask_n, ba_n - 1, bb_n + 1)

        # inventory urgency: make the reducing side sit at (or inside) the touch
        if q >= 0.7:
            target = ba_n - 1 if spread_n > 1 else ba_n
            ask_n = max(min(ask_n, target), bb_n + 1)
        elif q <= -0.7:
            target = bb_n + 1 if spread_n > 1 else bb_n
            bid_n = min(max(bid_n, target), ba_n - 1)
        if ask_n <= bid_n:
            ask_n = bid_n + 1

        orders = []
        buy_cap = max(0, self.max_pos - pos)
        sell_cap = max(0, self.max_pos + pos)

        # opportunistic take when the short-term signal clearly exceeds the spread
        take_thr = max(0.6 * t, 0.5 * sigma) + extra_ticks * t * 0.5
        if fair - ba > take_thr and q < 0.5 and buy_cap > 0:
            qty = min(5, self.max_qty, buy_cap)
            orders.append({"side": "buy", "type": "limit", "price": self._px(ba_n), "qty": int(qty)})
            buy_cap -= qty
        elif bb - fair > take_thr and q > -0.5 and sell_cap > 0:
            qty = min(5, self.max_qty, sell_cap)
            orders.append({"side": "sell", "type": "limit", "price": self._px(bb_n), "qty": int(qty)})
            sell_cap -= qty

        slots = self.max_orders - len(orders)
        per_side = max(1, min(3, slots // 2))
        gap = max(1, int(round(sigma / t)))

        buy_f = min(1.0, max(0.15, 1.0 - q))
        sell_f = min(1.0, max(0.15, 1.0 + q))

        buys = []
        for i in range(per_side):
            if buy_cap <= 0:
                break
            p = bid_n - i * gap
            if p <= 0:
                break
            base = self.max_qty * (buy_f if i == 0 else min(1.0, buy_f + 0.3))
            qty = int(min(self.max_qty, buy_cap, max(1, round(base))))
            if qty <= 0:
                break
            buys.append({"side": "buy", "type": "limit", "price": self._px(p), "qty": qty})
            buy_cap -= qty

        sells = []
        for i in range(per_side):
            if sell_cap <= 0:
                break
            p = ask_n + i * gap
            base = self.max_qty * (sell_f if i == 0 else min(1.0, sell_f + 0.3))
            qty = int(min(self.max_qty, sell_cap, max(1, round(base))))
            if qty <= 0:
                break
            sells.append({"side": "sell", "type": "limit", "price": self._px(p), "qty": qty})
            sell_cap -= qty

        # interleave so the top levels survive any truncation
        for i in range(max(len(buys), len(sells))):
            if i < len(buys):
                orders.append(buys[i])
            if i < len(sells):
                orders.append(sells[i])
        orders = orders[: self.max_orders]

        self.last_bid_px = self._px(bid_n) if buys else None
        self.last_ask_px = self._px(ask_n) if sells else None
        self.prev_pos = pos
        self.prev_mid = mid
        return orders
