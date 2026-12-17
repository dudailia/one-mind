# Strategy: Trades the "smart-vs-small" trade-size split of the tape, going with the signed flow of unusually large prints and against small-print flow, residualized online against book imbalance, aggregate signed flow, 5-step return, 240-step z-score and 80-step channel position, and steers toward a tanh-scaled target with market and passive orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_trades = []
        self.mids = []
        self.sizes = []
        self.thr = None
        self.eL = 0.0
        self.eS = 0.0
        self.aL = 1e-6
        self.aS = 1e-6
        self.flow = 0.0
        self.aflow = 1e-6

        self.nf = 5
        self.lam = 0.995
        self.mf = np.zeros(self.nf)
        self.mx = 0.0
        self.C = np.eye(self.nf) * 1e-3
        self.cfx = np.zeros(self.nf)
        self.res_var = 1.0
        self.n_upd = 0

        self.last_pos = None
        self.idle = 0
        self.dither = 1
        self.tgt_s = 0.0

    def _new_trades(self, cur):
        prev = self.prev_trades
        m = len(prev)
        n = len(cur)
        if m == 0:
            return cur
        for s in range(0, m + 1):
            k = m - s
            if k <= n and cur[:k] == prev[s:]:
                return cur[k:]
        return cur

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        pos = int(obs.get("position", 0))
        if self.last_pos is not None and pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        mid = float(obs.get("mid", 0.0) or 0.0)
        best_bid = float(obs.get("best_bid", mid) or mid)
        best_ask = float(obs.get("best_ask", mid) or mid)
        if mid <= 0:
            return []

        tp = list(obs.get("trade_prices") or [])
        tv = list(obs.get("trade_volumes") or [])
        nmin = min(len(tp), len(tv))
        cur = list(zip(tp[-nmin:] if nmin else [], tv[-nmin:] if nmin else []))
        new = self._new_trades(cur)
        self.prev_trades = cur

        # --- trade size classification ---
        for _, v in new:
            self.sizes.append(abs(float(v)))
        if len(self.sizes) > 400:
            self.sizes = self.sizes[-400:]
        step = int(obs.get("step", 0))
        if (self.thr is None or step % 10 == 0) and len(self.sizes) >= 10:
            self.thr = float(np.percentile(np.array(self.sizes), 75))
        thr = self.thr if self.thr is not None else 1e18

        L = 0.0
        S = 0.0
        tot = 0.0
        for _, v in new:
            v = float(v)
            tot += v
            if abs(v) >= thr and abs(v) > 0:
                L += v
            else:
                S += v
        a = 1.0 / 20.0
        self.eL = (1 - a) * self.eL + a * L
        self.eS = (1 - a) * self.eS + a * S
        self.aL = 0.99 * self.aL + 0.01 * abs(self.eL)
        self.aS = 0.99 * self.aS + 0.01 * abs(self.eS)
        self.flow = 0.8 * self.flow + 0.2 * tot
        self.aflow = 0.99 * self.aflow + 0.01 * abs(self.flow)
        x = self.eL / (self.aL + 1e-9) - 0.5 * self.eS / (self.aS + 1e-9)

        self.mids.append(mid)
        if len(self.mids) > 300:
            self.mids = self.mids[-300:]

        target = 0
        if len(self.mids) >= 60:
            bids = obs.get("bids") or []
            asks = obs.get("asks") or []
            bq = float(bids[0][1]) if bids else 0.0
            aq = float(asks[0][1]) if asks else 0.0
            imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0
            fl = self.flow / (self.aflow + 1e-9)
            r5 = math.log(mid / self.mids[-6]) * 100.0 if self.mids[-6] > 0 else 0.0
            w = np.array(self.mids[-240:])
            sd = float(np.std(w))
            z = (mid - float(np.mean(w))) / sd if sd > 1e-9 else 0.0
            w80 = self.mids[-80:]
            hi = max(w80)
            lo = min(w80)
            rng = hi - lo
            don = (mid - 0.5 * (hi + lo)) / (0.5 * rng) if rng > 1e-9 else 0.0
            f = np.array([imb, fl, r5, z, don])
            f = np.clip(f, -10, 10)

            lam = self.lam
            self.mf = lam * self.mf + (1 - lam) * f
            self.mx = lam * self.mx + (1 - lam) * x
            fc = f - self.mf
            xc = x - self.mx
            self.C = lam * self.C + (1 - lam) * np.outer(fc, fc)
            self.cfx = lam * self.cfx + (1 - lam) * fc * xc
            self.n_upd += 1
            try:
                beta = np.linalg.solve(self.C + 1e-4 * np.eye(self.nf), self.cfx)
            except Exception:
                beta = np.zeros(self.nf)
            res = xc - float(fc @ beta)
            self.res_var = 0.99 * self.res_var + 0.01 * res * res
            if self.n_upd >= 30:
                zr = res / math.sqrt(self.res_var + 1e-9)
                raw = 0.85 * self.max_pos * math.tanh(zr / 1.2)
                self.tgt_s = 0.7 * self.tgt_s + 0.3 * raw
                target = int(round(self.tgt_s))

        target = max(-self.max_pos, min(self.max_pos, target))
        delta = target - pos
        orders = []

        if abs(delta) >= 4:
            q = min(abs(delta), self.max_qty)
            orders.append({"side": "buy" if delta > 0 else "sell", "type": "market", "qty": q})
        elif abs(delta) >= 1:
            q = abs(delta)
            if self.idle >= 1:
                orders.append({"side": "buy" if delta > 0 else "sell", "type": "market", "qty": q})
            else:
                spread = best_ask - best_bid
                if delta > 0:
                    px = best_bid + self.tick if spread > 1.5 * self.tick else best_bid
                    orders.append({"side": "buy", "type": "limit", "price": self._rp(px), "qty": q})
                else:
                    px = best_ask - self.tick if spread > 1.5 * self.tick else best_ask
                    orders.append({"side": "sell", "type": "limit", "price": self._rp(px), "qty": q})
        else:
            if self.idle >= 1:
                d = self.dither
                if pos >= self.max_pos:
                    d = -1
                elif pos <= -self.max_pos:
                    d = 1
                orders.append({"side": "buy" if d > 0 else "sell", "type": "market", "qty": 1})
                self.dither = -d

        return orders[: self.max_orders]
