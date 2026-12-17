# Strategy: Online-learned microstructure predictor that regresses 10-step-ahead normalised mid returns on tape-to-quote dislocation, print-intensity and spread-shock features with trend controls, then trades only the trend-orthogonal part of the forecast.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.H = 10                 # forecast horizon (steps)
        self.nx = 8                 # [1, f1, f2, f3, c1, c2, c3, c4]
        self.forget = 0.997
        self.lam = 20.0
        self.XtX = np.zeros((self.nx, self.nx))
        self.Xty = np.zeros(self.nx)
        self.b0 = np.zeros(self.nx)
        self.b0[1] = -0.15          # prior: quotes running ahead of prints revert
        self.buf = []               # (x, mid)

        # residualisation of forecast against trend controls
        self.nc = 5                 # [1, c1..c4]
        self.Ccc = np.eye(self.nc) * 1e-3
        self.Ccs = np.zeros(self.nc)
        self.res_var = 1e-4

        self.var1 = None
        self.prev_mid = None
        self.spread_ema = None
        self.int_ema = 1.0
        self.ema_f = None
        self.ema_s = None
        self.mids = []

        self.prev_prices = []
        self.prev_vols = []

        self.sig = 0.0
        self.last_pos = None
        self.since_change = 0
        self.flip = 1

    def _new_trades(self, prices, vols):
        pp, pv = self.prev_prices, self.prev_vols
        n, m = len(prices), len(pp)
        if m == 0:
            return n
        kmax = min(n, m)
        for k in range(kmax, 0, -1):
            if pp[m - k:] == prices[:k] and pv[m - k:] == vols[:k]:
                return n - k
        return n

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(obs.get("best_ask", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        step = int(obs.get("step", 0))
        prices = [float(p) for p in (obs.get("trade_prices") or [])]
        vols = [float(q) for q in (obs.get("trade_volumes") or [])]

        if mid <= 0 or not math.isfinite(mid):
            if bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            else:
                return []
        spread = ba - bb if (ba > 0 and bb > 0 and ba > bb) else self.tick

        # --- volatility ---
        r1 = 0.0
        if self.prev_mid is not None and self.prev_mid > 0:
            r1 = math.log(mid / self.prev_mid)
            if self.var1 is None:
                self.var1 = max(r1 * r1, 1e-8)
            else:
                self.var1 += 0.02 * (r1 * r1 - self.var1)
        self.prev_mid = mid
        sd1 = math.sqrt(max(self.var1 if self.var1 is not None else 1e-6, 1e-10))

        # --- spread regime ---
        if self.spread_ema is None:
            self.spread_ema = spread
        sp_z = (spread - self.spread_ema) / max(0.5 * self.spread_ema, self.tick)
        self.spread_ema += 0.03 * (spread - self.spread_ema)

        # --- print intensity ---
        n_new = self._new_trades(prices, vols)
        self.prev_prices = prices
        self.prev_vols = vols
        int_z = (n_new - self.int_ema) / (math.sqrt(max(self.int_ema, 0.0)) + 1.0)
        self.int_ema += 0.05 * (n_new - self.int_ema)

        # --- features ---
        if len(prices) >= 3:
            tp = float(np.mean(prices[-10:]))
            f1 = (mid - tp) / max(self.spread_ema, self.tick)
        else:
            f1 = 0.0
        f1 = max(-4.0, min(4.0, f1))
        f2 = max(-4.0, min(4.0, f1 * max(-2.0, min(2.0, int_z))))
        sgn = 1.0 if r1 > 0 else (-1.0 if r1 < 0 else 0.0)
        f3 = max(-4.0, min(4.0, sp_z * sgn))

        # --- trend controls ---
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        self.ema_f += (2.0 / 21.0) * (mid - self.ema_f)
        self.ema_s += (2.0 / 81.0) * (mid - self.ema_s)
        self.mids.append(mid)
        if len(self.mids) > 61:
            self.mids.pop(0)
        c1 = math.log(self.ema_f / self.ema_s) / (sd1 * math.sqrt(40.0))
        win = self.mids[-60:]
        hi, lo = max(win), min(win)
        c2 = (2.0 * (mid - lo) / (hi - lo) - 1.0) if hi > lo else 0.0
        m8 = self.mids[-9] if len(self.mids) >= 9 else self.mids[0]
        m30 = self.mids[-31] if len(self.mids) >= 31 else self.mids[0]
        c3 = math.log(mid / m8) / (sd1 * math.sqrt(8.0))
        c4 = math.log(mid / m30) / (sd1 * math.sqrt(30.0))
        c1, c3, c4 = [max(-5.0, min(5.0, v)) for v in (c1, c3, c4)]

        x = np.array([1.0, f1, f2, f3, c1, c2, c3, c4])

        # --- learn from matured sample ---
        self.buf.append((x, mid))
        if len(self.buf) > self.H:
            x_old, m_old = self.buf.pop(0)
            y = math.log(mid / m_old) / (sd1 * math.sqrt(self.H))
            y = max(-5.0, min(5.0, y))
            self.XtX *= self.forget
            self.Xty *= self.forget
            self.XtX += np.outer(x_old, x_old)
            self.Xty += x_old * y

        A = self.XtX + self.lam * np.eye(self.nx)
        b = np.linalg.solve(A, self.Xty + self.lam * self.b0)

        # forecast from microstructure features only (partial effect)
        s = float(b[1] * f1 + b[2] * f2 + b[3] * f3)

        # --- residualise against trend controls ---
        c = np.array([1.0, c1, c2, c3, c4])
        self.Ccc *= 0.995
        self.Ccs *= 0.995
        self.Ccc += np.outer(c, c)
        self.Ccs += c * s
        beta = np.linalg.solve(self.Ccc + 1e-2 * np.eye(self.nc), self.Ccs)
        s_res = s - float(beta @ c)
        self.res_var += 0.02 * (s_res * s_res - self.res_var)
        z = s_res / math.sqrt(max(self.res_var, 1e-8))
        z = max(-4.0, min(4.0, z))

        self.sig += 0.5 * (math.tanh(0.8 * z) - self.sig)

        warm = min(1.0, step / 80.0)
        liq = 1.0 / (1.0 + max(0.0, sp_z))
        target = self.sig * 0.85 * self.max_pos * liq * (0.3 + 0.7 * warm)
        target = int(round(max(-self.max_pos, min(self.max_pos, target))))

        # --- activity tracking ---
        if self.last_pos is None or pos != self.last_pos:
            self.since_change = 0
        else:
            self.since_change += 1
        self.last_pos = pos

        orders = []

        def lim(side, price, qty):
            qty = int(min(qty, self.max_qty))
            if qty > 0 and price > 0 and len(orders) < self.max_orders:
                orders.append({"side": side, "type": "limit",
                               "price": round(round(price / self.tick) * self.tick, 2),
                               "qty": qty})

        def mkt(side, qty):
            qty = int(min(qty, self.max_qty))
            if qty > 0 and len(orders) < self.max_orders:
                orders.append({"side": side, "type": "market", "qty": qty})

        diff = target - pos
        ad = abs(diff)
        if ad >= 1:
            side = "buy" if diff > 0 else "sell"
            if ad >= 3 or self.since_change >= 2:
                n_mkt = max(1, int(math.ceil(min(ad, self.max_qty) * min(1.0, 0.4 + ad / 20.0))))
                mkt(side, n_mkt)
                rest = ad - n_mkt
                if rest > 0:
                    lim(side, bb if side == "buy" else ba, rest)
            else:
                lim(side, bb if side == "buy" else ba, ad)
        else:
            if self.since_change >= 2:
                side = "buy" if self.flip > 0 else "sell"
                if (side == "buy" and pos < self.max_pos) or (side == "sell" and pos > -self.max_pos):
                    mkt(side, 1)
                self.flip = -self.flip
            else:
                if pos < self.max_pos:
                    lim("buy", bb, 1)
                if pos > -self.max_pos:
                    lim("sell", ba, 1)

        return orders
