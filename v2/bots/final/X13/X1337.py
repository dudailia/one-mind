# Strategy: Slow diffusion-regime trader that estimates over ~256 steps whether 8/16/32-step mid returns scale super- or sub-diffusively (Lo-MacKinlay variance-ratio z-scores) and uses that regime to either follow or fade the volatility-normalised 80-step least-squares trend slope, steering inventory gradually toward a heavily smoothed target with small market orders and skewed passive touch quotes.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.W = 256
        self.qs = (8, 16, 32)
        self.L = 80
        self.keep = 420
        self.lmids = []
        self.zreg = 0.0
        self.sig = 0.0
        self.last_pos = None
        self.idle = 0
        self.dither_dir = 1
        t = np.arange(self.L, dtype=float)
        self.tc = t - t.mean()
        self.tss = float((self.tc ** 2).sum())

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _regime_signal(self):
        n = len(self.lmids)
        if n < self.L + 5:
            return 0.0
        W = min(self.W, n - 1)
        c = np.asarray(self.lmids[-(W + 1):], dtype=float)
        r1 = np.diff(c)
        mu = float(r1.mean())
        v1 = float(((r1 - mu) ** 2).mean())
        if not (v1 > 1e-14):
            return 0.0

        # Variance-ratio regime (only once enough history exists)
        if W >= 3 * max(self.qs):
            zs = []
            for q in self.qs:
                rq = c[q:] - c[:-q]
                vq = float(((rq - q * mu) ** 2).mean())
                vr = vq / (q * v1)
                se = math.sqrt(2.0 * (2 * q - 1) * (q - 1) / (3.0 * q * W))
                zs.append((vr - 1.0) / max(se, 1e-9))
            zbar = float(np.mean(zs))
            if not math.isfinite(zbar):
                zbar = 0.0
            zbar = max(-5.0, min(5.0, zbar))
            self.zreg = 0.97 * self.zreg + 0.03 * zbar

        # Slow least-squares trend slope over L steps, normalised by diffusion scale
        y = np.asarray(self.lmids[-self.L:], dtype=float)
        slope = float((self.tc * (y - y.mean())).sum() / self.tss)
        move = slope * (self.L - 1)
        d = move / math.sqrt(v1 * self.L)
        if not math.isfinite(d):
            d = 0.0
        phi = math.tanh(self.zreg / 1.5)
        return phi * math.tanh(d / 1.5)

    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            bid = float(obs.get("best_bid", 0.0) or 0.0)
            ask = float(obs.get("best_ask", 0.0) or 0.0)
            mid = float(obs.get("mid", 0.0) or 0.0)
            if not (mid > 0 and math.isfinite(mid)):
                if bid > 0 and ask > 0:
                    mid = 0.5 * (bid + ask)
                elif self.lmids:
                    mid = math.exp(self.lmids[-1])
                else:
                    return []
            self.lmids.append(math.log(mid))
            if len(self.lmids) > self.keep:
                self.lmids = self.lmids[-self.keep:]

            pos = int(obs.get("position", 0) or 0)
            if self.last_pos is not None and pos == self.last_pos:
                self.idle += 1
            else:
                self.idle = 0
            self.last_pos = pos

            raw = self._regime_signal()
            self.sig = 0.93 * self.sig + 0.07 * raw
            target = int(round(self.max_pos * max(-1.0, min(1.0, 1.8 * self.sig))))
            diff = target - pos

            mkt_qty = 0
            mkt_side = None
            if abs(diff) >= 2:
                mkt_qty = min(4, max(1, int(math.ceil(abs(diff) * 0.15))))
                mkt_side = "buy" if diff > 0 else "sell"
            elif diff != 0 and self.idle >= 1:
                mkt_qty = 1
                mkt_side = "buy" if diff > 0 else "sell"
            elif self.idle >= 2:
                d = self.dither_dir
                if pos >= self.max_pos:
                    d = -1
                elif pos <= -self.max_pos:
                    d = 1
                mkt_qty = 1
                mkt_side = "buy" if d > 0 else "sell"
                self.dither_dir = -d
            if mkt_side is not None and mkt_qty > 0:
                if mkt_side == "buy":
                    mkt_qty = min(mkt_qty, self.max_pos - pos)
                else:
                    mkt_qty = min(mkt_qty, self.max_pos + pos)
                if mkt_qty > 0:
                    orders.append({"side": mkt_side, "type": "market", "qty": int(min(mkt_qty, self.max_qty))})

            if bid > 0 and ask > 0 and ask > bid:
                skew = int(diff / 6) if diff >= 0 else -int(-diff / 6)
                bq = max(0, min(6, 2 + skew))
                aq = max(0, min(6, 2 - skew))
                bq = min(bq, max(0, self.max_pos - pos))
                aq = min(aq, max(0, self.max_pos + pos))
                if bq > 0 and len(orders) < self.max_orders:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._round(bid), "qty": int(min(bq, self.max_qty))})
                if aq > 0 and len(orders) < self.max_orders:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._round(ask), "qty": int(min(aq, self.max_qty))})
        except Exception:
            return []
        return orders[: self.max_orders]
