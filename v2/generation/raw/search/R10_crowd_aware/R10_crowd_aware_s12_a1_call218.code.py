# Strategy: Detects order-flow absorption (signed trade volume that fails to move the mid as much as a rolling impact regression predicts, revealing hidden passive liquidity) and trades on the side of that hidden liquidity, tilted by deep-book (levels 3-5) depth asymmetry, executing mostly passively with forced small market orders to stay active.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxpos = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxn = int(params.get("max_orders_per_tick", 10))
        self.prev_trades = []
        self.prev_mid = None
        self.f_hist = []
        self.d_hist = []
        self.ref_hist = []
        self.state = 0.0
        self.last_pos = 0
        self.idle = 0
        self.dither = 1
        self.W = 80
        self.S = 6

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _new_trades(self, cur):
        prev = self.prev_trades
        if not prev:
            return cur
        L = len(cur)
        P = len(prev)
        for n in range(0, L + 1):
            m = L - n
            if m == 0:
                return cur
            if m <= P and cur[:m] == prev[P - m:]:
                return cur[m:]
        return cur

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        tp = list(obs.get("trade_prices") or [])
        tv = list(obs.get("trade_volumes") or [])
        n = min(len(tp), len(tv))
        cur = [(float(tp[len(tp) - n + i]), float(tv[len(tv) - n + i])) for i in range(n)]

        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if mid is None or not math.isfinite(float(mid)):
            if cur:
                mid = cur[-1][0]
            elif self.prev_mid is not None:
                mid = self.prev_mid
            else:
                return []
        mid = float(mid)
        if bb is None or not math.isfinite(float(bb)):
            bb = mid - tick
        if ba is None or not math.isfinite(float(ba)):
            ba = mid + tick
        bb = float(bb)
        ba = float(ba)

        # ---- per-step flow and mid change ----
        new = self._new_trades(cur)
        self.prev_trades = cur
        f = float(sum(v for _, v in new))
        d = 0.0 if self.prev_mid is None else (mid - self.prev_mid) / tick
        self.prev_mid = mid
        self.f_hist.append(f)
        self.d_hist.append(d)
        if len(self.f_hist) > self.W:
            self.f_hist = self.f_hist[-self.W:]
            self.d_hist = self.d_hist[-self.W:]

        # reference price estimate for band safety
        self.ref_hist.append(cur[-1][0] if cur else mid)
        if len(self.ref_hist) > 300:
            self.ref_hist = self.ref_hist[-300:]
        ref = float(np.mean(self.ref_hist))
        hi_band = ref * 1.048
        lo_band = ref * 0.952

        # ---- absorption signal ----
        abs_sig = 0.0
        S = self.S
        if len(self.f_hist) >= 20:
            fa = np.array(self.f_hist)
            da = np.array(self.d_hist)
            den = float(np.dot(fa, fa))
            k = float(np.dot(fa, da)) / (den + 1e-6) if den > 1e-9 else 0.0
            k = max(0.0, k)
            resid = da - k * fa
            sd_r = float(np.std(resid)) * math.sqrt(S) + 1e-6
            sd_f = float(np.std(fa)) * math.sqrt(S) + 1e-6
            F = float(np.sum(fa[-S:]))
            D = float(np.sum(da[-S:]))
            A = k * F - D  # expected move minus realized move
            fs = F / sd_f
            z = A / sd_r
            if F != 0.0 and abs(fs) > 0.8 and A * F > 0 and k > 0:
                # flow under-reacted: hidden liquidity on the other side -> side with it
                abs_sig = -math.copysign(1.0, F) * min(abs(z), 3.0) * min(abs(fs), 3.0) / 3.0
            elif F != 0.0 and abs(fs) > 1.2 and A * F < 0 and abs(z) > 1.5:
                # thin-book overreaction relative to flow: liquidity vacuum, lean with flow lightly
                abs_sig = 0.3 * math.copysign(1.0, F) * min(abs(z), 3.0) / 3.0

        # ---- deep book asymmetry (levels 3-5, ignoring top) ----
        def deep_qty(levels):
            if len(levels) >= 3:
                sel = levels[2:5]
            else:
                sel = levels[1:]
            s = 0.0
            for lv in sel:
                try:
                    s += float(lv[1])
                except Exception:
                    pass
            return s

        db = deep_qty(bids)
        da_ = deep_qty(asks)
        deep = (db - da_) / (db + da_) if (db + da_) > 0 else 0.0

        self.state = 0.9 * self.state + 0.35 * abs_sig + 0.15 * deep
        self.state = max(-3.0, min(3.0, self.state))
        target = int(round(self.maxpos * math.tanh(self.state)))
        target = max(-self.maxpos, min(self.maxpos, target))

        # ---- activity tracking ----
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        orders = []
        gap = target - pos
        spread = ba - bb

        def add_limit(side, price, qty):
            qty = int(min(self.maxq, max(0, qty)))
            if qty <= 0 or len(orders) >= self.maxn:
                return
            if side == "buy":
                price = min(price, hi_band)
            else:
                price = max(price, lo_band)
            orders.append({"side": side, "type": "limit", "price": self._rp(price), "qty": qty})

        def add_market(side, qty):
            qty = int(min(self.maxq, max(0, qty)))
            if qty <= 0 or len(orders) >= self.maxn:
                return
            if side == "buy" and ba > hi_band:
                add_limit("buy", hi_band, qty)
                return
            if side == "sell" and bb < lo_band:
                add_limit("sell", lo_band, qty)
                return
            orders.append({"side": side, "type": "market", "qty": qty})

        forced = self.idle >= 2

        if gap != 0:
            side = "buy" if gap > 0 else "sell"
            ag = abs(gap)
            if ag >= 25 or forced:
                mq = min(self.maxq, ag) if ag >= 25 else max(1, min(5, ag))
                add_market(side, mq)
                rem = ag - mq
            else:
                rem = ag
            if rem > 0:
                if side == "buy":
                    px = bb + tick if spread > 1.5 * tick else bb
                else:
                    px = ba - tick if spread > 1.5 * tick else ba
                add_limit(side, px, rem)
        else:
            # at target: probe with a small passive order, force a tiny trade if idle
            side = "buy" if self.dither > 0 else "sell"
            if abs(pos + (2 if side == "buy" else -2)) > self.maxpos:
                side = "sell" if side == "buy" else "buy"
            if forced:
                add_market(side, 2)
                self.dither = -self.dither
            else:
                px = bb if side == "buy" else ba
                add_limit(side, px, 3)

        return orders
