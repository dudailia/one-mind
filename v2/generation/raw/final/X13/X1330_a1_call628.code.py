# Strategy: Extreme-recency (Aroon-style) timing trader that measures how many steps have passed since the latest ~50-step mid high versus low, weights that by range-versus-noise confirmation, learns online (decayed, shrunk) whether such timing predicts 10-step forward moves, and steers inventory to the forecast with market and touch-joining limit orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.N = 50          # extreme-recency window
        self.H = 10          # forecast horizon for online learning
        self.mids = []
        self.osc_hist = []
        self.var = None
        self.ema_osc = 0.0
        self.sxx = 0.0
        self.sxy = 0.0
        self.lam = 0.995
        self.prior_beta = 0.3
        self.prior_k = 5.0
        self.pv = 0.0
        self.last_mid = None

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        mid = obs.get("mid", None)
        if mid is None or not math.isfinite(mid) or mid <= 0:
            if self.last_mid is None:
                return []
            mid = self.last_mid
        mid = float(mid)

        # volatility (per-step) estimate
        if self.mids:
            d = mid - self.mids[-1]
            if self.var is None:
                self.var = max(d * d, self.tick * self.tick)
            else:
                self.var = 0.97 * self.var + 0.03 * d * d
        self.last_mid = mid
        self.mids.append(mid)
        keep = self.N + self.H + 5
        if len(self.mids) > keep:
            self.mids = self.mids[-keep:]
        var = self.var if self.var is not None else self.tick * self.tick
        sigma = math.sqrt(max(var, 1e-12)) + 1e-9

        # extreme-recency oscillator
        w = self.mids[-self.N:]
        n = len(w)
        raw = 0.0
        if n >= 8:
            arr = np.asarray(w, dtype=float)
            rev = arr[::-1]
            t_hi = int(np.argmax(rev))   # steps since most recent high
            t_lo = int(np.argmin(rev))   # steps since most recent low
            osc = (t_lo - t_hi) / float(n - 1)
            rng = (float(arr.max()) - float(arr.min())) / (sigma * math.sqrt(n))
            conf = min(1.0, rng / 2.0)
            raw = osc * conf
        self.ema_osc = 0.8 * self.ema_osc + 0.2 * raw
        self.osc_hist.append(self.ema_osc)
        if len(self.osc_hist) > keep:
            self.osc_hist = self.osc_hist[-keep:]

        # online learning of the timing -> forward-return relationship
        H = self.H
        if len(self.osc_hist) > H and len(self.mids) > H:
            x = self.osc_hist[-H - 1]
            y = (mid - self.mids[-H - 1]) / (sigma * math.sqrt(H))
            y = max(-4.0, min(4.0, y))
            self.sxx = self.lam * self.sxx + x * x
            self.sxy = self.lam * self.sxy + x * y
        beta = (self.sxy + self.prior_beta * self.prior_k) / (self.sxx + self.prior_k)

        pred = beta * self.ema_osc
        self.pv = 0.99 * self.pv + 0.01 * pred * pred
        scale = max(math.sqrt(self.pv), 0.05)
        z = pred / scale
        target = int(round(self.max_pos * math.tanh(0.8 * z)))

        # damp in abnormally wide spreads
        spread = obs.get("spread", None)
        if spread is not None and math.isfinite(spread) and spread > 0:
            if spread > 6 * max(sigma, self.tick):
                target = int(round(target * 0.5))
        target = max(-self.max_pos, min(self.max_pos, target))

        pos = int(obs.get("position", 0))
        diff = target - pos
        if diff == 0:
            return []

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        best_bid = obs.get("best_bid", None)
        best_ask = obs.get("best_ask", None)
        if (best_bid is None or not math.isfinite(best_bid)) and bids:
            best_bid = bids[0][0]
        if (best_ask is None or not math.isfinite(best_ask)) and asks:
            best_ask = asks[0][0]

        orders = []
        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)

        # aggressive part for larger gaps
        if remaining >= 3:
            mkt = min(remaining - 1, self.max_qty)
            if mkt > 0:
                orders.append({"side": side, "type": "market", "qty": int(mkt)})
                remaining -= mkt

        # passive part: join or improve the touch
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
