# Strategy: Multi-horizon variance-ratio regime trader that measures over ~120 steps whether 4/8/16-step mid returns scale super- or sub-diffusively (Lo-MacKinlay z-scores), then follows the drift-neutral 12-step move when the market is persistent and fades it when it is mean-reverting, stepping inventory toward a smooth target with small market orders plus skewed passive touch quotes.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.W = 120
        self.qs = (4, 8, 16)
        self.H = 12
        self.keep = 400
        self.lmids = []
        self.zreg = 0.0
        self.sig = 0.0
        self.last_pos = None
        self.idle = 0
        self.dither_dir = 1

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _regime_signal(self):
        W = self.W
        qmax = max(self.qs)
        n = len(self.lmids)
        if n < W + qmax + 2:
            return 0.0
        c = np.asarray(self.lmids[-(W + 1):], dtype=float)
        r1 = np.diff(c)
        mu = float(r1.mean())
        v1 = float(((r1 - mu) ** 2).mean())
        if not (v1 > 1e-14):
            return 0.0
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
        zbar = max(-6.0, min(6.0, zbar))
        self.zreg = 0.9 * self.zreg + 0.1 * zbar
        H = self.H
        move = self.lmids[-1] - self.lmids[-1 - H] - H * mu
        d = move / math.sqrt(v1 * H)
        if not math.isfinite(d):
            d = 0.0
        phi = math.tanh(self.zreg / 1.5)
        return phi * math.tanh(d / 1.2)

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
            self.sig = 0.7 * self.sig + 0.3 * raw
            target = int(round(self.max_pos * max(-1.0, min(1.0, 1.6 * self.sig))))
            diff = target - pos

            # Market orders toward target
            mkt_qty = 0
            mkt_side = None
            if abs(diff) >= 3:
                mkt_qty = min(self.max_qty, max(1, int(abs(diff) * 0.35)))
                mkt_side = "buy" if diff > 0 else "sell"
            elif self.idle >= 2 and diff != 0:
                mkt_qty = 1
                mkt_side = "buy" if diff > 0 else "sell"
            elif self.idle >= 3:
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
                    orders.append({"side": mkt_side, "type": "market", "qty": int(mkt_qty)})

            # Skewed passive quotes at the touch
            if bid > 0 and ask > 0 and ask > bid:
                skew = int(diff / 4) if diff >= 0 else -int(-diff / 4)
                bq = max(0, min(8, 3 + skew))
                aq = max(0, min(8, 3 - skew))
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
