# Strategy: Fast extreme-recency (Aroon-style) timing trader that measures steps since the latest 12- and 24-step mid highs versus lows, projects out any component explained by the slow EMA-deviation of price, learns online (decayed, drift-neutral, shrunk) whether the residual timing predicts 4-step forward moves, and steers inventory to that forecast with market and touch-joining limit orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.windows = (12, 24)
        self.H = 4
        self.keep = 40
        self.mids = []
        self.x_hist = []
        self.var = None
        self.last_mid = None
        # slow EMA deviation (to be projected out)
        self.ema_slow = None
        self.dev_var = None
        # orthogonalisation regression (osc on dev)
        self.s_dd = 1e-6
        self.s_od = 0.0
        self.lam_o = 0.99
        # fast oscillator smoothing
        self.osc_s = 0.0
        # online forecast learning
        self.lam = 0.99
        self.mx = 0.0
        self.my = 0.0
        self.sxx = 0.0
        self.sxy = 0.0
        self.prior_beta = 0.3
        self.prior_k = 8.0
        self.pv = 0.0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _aroon(self, arr, n, sigma):
        w = arr[-n:]
        m = len(w)
        if m < 6:
            return 0.0
        rev = w[::-1]
        t_hi = int(np.argmax(rev))
        t_lo = int(np.argmin(rev))
        osc = (t_lo - t_hi) / float(m - 1)
        rng = (float(w.max()) - float(w.min())) / (sigma * math.sqrt(m))
        conf = min(1.0, rng / 1.5)
        return osc * conf

    def _tick(self, obs):
        mid = obs.get("mid", None)
        if mid is None or not math.isfinite(mid) or mid <= 0:
            if self.last_mid is None:
                return []
            mid = self.last_mid
        mid = float(mid)

        if self.mids:
            d = mid - self.mids[-1]
            if self.var is None:
                self.var = max(d * d, self.tick * self.tick)
            else:
                self.var = 0.95 * self.var + 0.05 * d * d
        self.last_mid = mid
        self.mids.append(mid)
        if len(self.mids) > self.keep:
            self.mids = self.mids[-self.keep:]
        var = self.var if self.var is not None else self.tick * self.tick
        sigma = math.sqrt(max(var, 1e-12)) + 1e-9

        # slow EMA deviation, normalised
        if self.ema_slow is None:
            self.ema_slow = mid
        else:
            self.ema_slow += (2.0 / 201.0) * (mid - self.ema_slow)
        dev_raw = mid - self.ema_slow
        if self.dev_var is None:
            self.dev_var = max(dev_raw * dev_raw, var)
        else:
            self.dev_var = 0.99 * self.dev_var + 0.01 * dev_raw * dev_raw
        dev = dev_raw / (math.sqrt(max(self.dev_var, 1e-12)) + 1e-9)
        dev = max(-4.0, min(4.0, dev))

        # fast multi-window extreme-recency oscillator
        arr = np.asarray(self.mids, dtype=float)
        raw = 0.0
        cnt = 0
        for n in self.windows:
            if len(arr) >= 6:
                raw += self._aroon(arr, n, sigma)
                cnt += 1
        if cnt:
            raw /= cnt
        self.osc_s = 0.5 * self.osc_s + 0.5 * raw

        # project out the component explained by slow EMA deviation
        self.s_dd = self.lam_o * self.s_dd + dev * dev
        self.s_od = self.lam_o * self.s_od + self.osc_s * dev
        b = self.s_od / (self.s_dd + 1e-6)
        x = self.osc_s - b * dev

        self.x_hist.append(x)
        if len(self.x_hist) > self.keep:
            self.x_hist = self.x_hist[-self.keep:]

        # online drift-neutral learning of residual timing -> 4-step forward move
        H = self.H
        if len(self.x_hist) > H and len(self.mids) > H:
            xo = self.x_hist[-H - 1]
            y = (mid - self.mids[-H - 1]) / (sigma * math.sqrt(H))
            y = max(-4.0, min(4.0, y))
            self.mx = self.lam * self.mx + (1 - self.lam) * xo
            self.my = self.lam * self.my + (1 - self.lam) * y
            xc = xo - self.mx
            yc = y - self.my
            self.sxx = self.lam * self.sxx + xc * xc
            self.sxy = self.lam * self.sxy + xc * yc
        beta = (self.sxy + self.prior_beta * self.prior_k) / (self.sxx + self.prior_k)
        beta = max(-1.5, min(1.5, beta))

        pred = beta * (x - self.mx)
        self.pv = 0.98 * self.pv + 0.02 * pred * pred
        scale = max(math.sqrt(self.pv), 0.03)
        z = pred / scale
        target = int(round(self.max_pos * math.tanh(0.9 * z)))

        spread = obs.get("spread", None)
        if spread is not None and math.isfinite(spread) and spread > 0:
            if spread > 6 * max(sigma, self.tick):
                target = int(round(target * 0.5))
        target = max(-self.max_pos, min(self.max_pos, target))

        pos = int(obs.get("position", 0))
        diff = target - pos

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        best_bid = obs.get("best_bid", None)
        best_ask = obs.get("best_ask", None)
        if (best_bid is None or not math.isfinite(best_bid)) and bids:
            best_bid = bids[0][0]
        if (best_ask is None or not math.isfinite(best_ask)) and asks:
            best_ask = asks[0][0]

        orders = []
        if diff == 0:
            # keep light passive presence on both sides so position keeps turning over
            if best_bid is not None and math.isfinite(best_bid) and pos < self.max_pos:
                orders.append({"side": "buy", "type": "limit",
                               "price": float(round(round(best_bid / self.tick) * self.tick, 2)), "qty": 1})
            if best_ask is not None and math.isfinite(best_ask) and pos > -self.max_pos:
                orders.append({"side": "sell", "type": "limit",
                               "price": float(round(round(best_ask / self.tick) * self.tick, 2)), "qty": 1})
            return orders[: self.max_orders]

        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)

        if remaining >= 2:
            mkt = min(remaining - 1, self.max_qty)
            if mkt > 0:
                orders.append({"side": side, "type": "market", "qty": int(mkt)})
                remaining -= mkt

        if remaining > 0 and len(orders) < self.max_orders:
            px = None
            if side == "buy" and best_bid is not None and math.isfinite(best_bid):
                px = best_bid
                if best_ask is not None and math.isfinite(best_ask) and best_ask - best_bid > 1.5 * self.tick:
                    px = best_bid + self.tick
            elif side == "sell" and best_ask is not None and math.isfinite(best_ask):
                px = best_ask
                if best_bid is not None and math.isfinite(best_bid) and best_ask - best_bid > 1.5 * self.tick:
                    px = best_ask - self.tick
            if px is None:
                px = mid - self.tick if side == "buy" else mid + self.tick
            px = round(round(px / self.tick) * self.tick, 2)
            qty = int(min(remaining, self.max_qty))
            if qty > 0 and px > 0:
                orders.append({"side": side, "type": "limit", "price": float(px), "qty": qty})

        return orders[: self.max_orders]
