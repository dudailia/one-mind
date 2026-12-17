# Strategy: Small-print noise fader that isolates only below-median-size trades, accumulates their signed volume in a ~30-step decaying memory normalised by its own variability, and leans against that retail-like flow by stepping inventory toward a contrarian target with small market orders and passive touch quotes.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_prices = []
        self.prev_vols = []
        self.size_hist = []
        self.size_hist_max = 400
        self.decay = math.exp(-1.0 / 30.0)
        self.flow = 0.0
        self.var_alpha = 1.0 / 150.0
        self.flow_var = 0.0
        self.flow_mean = 0.0
        self.nobs = 0
        self.last_pos = None
        self.idle = 0
        self.dither = 1

    def _new_trades(self, prices, vols):
        pp, pv = self.prev_prices, self.prev_vols
        n_prev, n_cur = len(pp), len(prices)
        if n_prev == 0:
            return list(zip(prices, vols))
        best = 0
        max_l = min(n_prev, n_cur)
        for L in range(max_l, 0, -1):
            ok = True
            off = n_prev - L
            for i in range(L):
                if pp[off + i] != prices[i] or pv[off + i] != vols[i]:
                    ok = False
                    break
            if ok:
                best = L
                break
        return list(zip(prices[best:], vols[best:]))

    def on_tick(self, obs: dict) -> list:
        prices = list(obs.get("trade_prices", []) or [])
        vols = list(obs.get("trade_vols", obs.get("trade_volumes", [])) or [])
        n = min(len(prices), len(vols))
        prices, vols = prices[-n:] if n else [], vols[-n:] if n else []
        new = self._new_trades(prices, vols)
        self.prev_prices, self.prev_vols = prices, vols

        # small-trade threshold from rolling size history (before adding new)
        if len(self.size_hist) >= 20:
            thr = float(np.median(self.size_hist))
        else:
            thr = float("inf")

        small_flow = 0.0
        for p, v in new:
            a = abs(v)
            if a <= 0:
                continue
            if a <= thr:
                small_flow += v
            self.size_hist.append(a)
        if len(self.size_hist) > self.size_hist_max:
            self.size_hist = self.size_hist[-self.size_hist_max:]

        self.flow = self.flow * self.decay + small_flow
        self.nobs += 1
        a = self.var_alpha if self.nobs > 30 else 1.0 / self.nobs
        self.flow_mean += a * (self.flow - self.flow_mean)
        d = self.flow - self.flow_mean
        self.flow_var += a * (d * d - self.flow_var)
        sd = math.sqrt(self.flow_var) if self.flow_var > 1e-12 else 0.0
        z = (self.flow / sd) if sd > 0 else 0.0

        # contrarian: fade small-print pressure
        s = -math.tanh(z / 1.5)
        target = int(round(s * self.max_pos * 0.9))
        target = max(-self.max_pos, min(self.max_pos, target))

        pos = int(obs.get("position", 0))
        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        orders = []
        diff = target - pos

        if abs(diff) >= 3:
            q = min(self.max_qty, max(1, abs(diff) // 2 + 1))
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)})
        elif self.idle >= 2:
            if diff != 0:
                side = "buy" if diff > 0 else "sell"
            else:
                side = "buy" if self.dither > 0 else "sell"
                self.dither = -self.dither
                if (side == "buy" and pos >= self.max_pos) or (side == "sell" and pos <= -self.max_pos):
                    side = "sell" if side == "buy" else "buy"
            orders.append({"side": side, "type": "market", "qty": 1})

        # passive touch quotes skewed toward target
        if bb is not None and ba is not None and bb > 0 and ba > bb:
            rem = target - pos
            bq = 1 + max(0, min(self.max_qty - 1, rem // 2)) if rem >= 0 else 1
            aq = 1 + max(0, min(self.max_qty - 1, (-rem) // 2)) if rem <= 0 else 1
            if pos + bq <= self.max_pos:
                orders.append({"side": "buy", "type": "limit", "price": round(float(bb), 2), "qty": int(bq)})
            if pos - aq >= -self.max_pos:
                orders.append({"side": "sell", "type": "limit", "price": round(float(ba), 2), "qty": int(aq)})

        return orders[: self.max_orders]
