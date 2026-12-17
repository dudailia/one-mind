# Strategy: Event-flow trader that builds a ~10-step decaying signal from Cont-style order-flow imbalance (changes in best-quote prices and queue sizes between steps), removes online whatever part of it is explained by static top-of-book imbalance and recent signed trade flow, and targets a position from that residual using passive touch orders with market-order catch-up when idle.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_bp = None
        self.prev_ap = None
        self.prev_bq = None
        self.prev_aq = None

        self.ofi_scale = 1.0       # EWMA of |raw OFI|
        self.ofi_ema = 0.0         # decaying OFI accumulator (~10 steps)
        self.a_ofi = 0.10

        # online orthogonalization of ofi_ema against [imbalance, flow]
        self.lam = 0.995
        self.Sxx = np.eye(2) * 1.0
        self.Sxy = np.zeros(2)

        self.res_var = 1.0
        self.sig_ema = 0.0

        self.last_pos = 0
        self.idle = 0
        self.dither_dir = 1

    def _clip_qty(self, q):
        return int(max(0, min(self.max_qty, q)))

    def on_tick(self, obs: dict) -> list:
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        if not bids or not asks:
            return []

        bp, bq = float(bids[0][0]), float(bids[0][1])
        ap, aq = float(asks[0][0]), float(asks[0][1])
        if ap <= bp:
            return []
        tick = self.tick

        # --- Cont order-flow imbalance from quote changes ---
        raw = 0.0
        if self.prev_bp is not None:
            e_b = (bq if bp >= self.prev_bp - 1e-9 else 0.0) - \
                  (self.prev_bq if bp <= self.prev_bp + 1e-9 else 0.0)
            e_a = (aq if ap <= self.prev_ap + 1e-9 else 0.0) - \
                  (self.prev_aq if ap >= self.prev_ap - 1e-9 else 0.0)
            raw = e_b - e_a
        self.prev_bp, self.prev_ap, self.prev_bq, self.prev_aq = bp, ap, bq, aq

        self.ofi_scale = 0.97 * self.ofi_scale + 0.03 * abs(raw)
        norm = raw / (self.ofi_scale + 1e-6)
        norm = max(-4.0, min(4.0, norm))
        self.ofi_ema = (1 - self.a_ofi) * self.ofi_ema + self.a_ofi * norm

        # --- control features (what other traders use) ---
        imb = (bq - aq) / (bq + aq + 1e-9)
        tv = obs.get("trade_volumes") or []
        recent = tv[-10:]
        if recent:
            tot = sum(abs(float(v)) for v in recent)
            flow = sum(float(v) for v in recent) / (tot + 1e-9)
        else:
            flow = 0.0
        x = np.array([imb, flow])

        # residualize via exponentially-weighted least squares
        self.Sxx = self.lam * self.Sxx + np.outer(x, x)
        self.Sxy = self.lam * self.Sxy + x * self.ofi_ema
        try:
            beta = np.linalg.solve(self.Sxx + 1e-3 * np.eye(2), self.Sxy)
        except Exception:
            beta = np.zeros(2)
        resid = self.ofi_ema - float(beta @ x)

        self.res_var = 0.98 * self.res_var + 0.02 * resid * resid
        z = resid / math.sqrt(self.res_var + 1e-9)
        z = max(-3.0, min(3.0, z))
        self.sig_ema = 0.7 * self.sig_ema + 0.3 * z

        target = int(round(max(-1.0, min(1.0, self.sig_ema / 2.0)) * self.max_pos))
        diff = target - pos

        orders = []
        spread_ticks = int(round((ap - bp) / tick))

        def limit(side, price, q):
            q = self._clip_qty(q)
            if q > 0:
                orders.append({"side": side, "type": "limit",
                               "price": round(price, 2), "qty": q})

        def market(side, q):
            q = self._clip_qty(q)
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": q})

        strong = abs(self.sig_ema) > 1.6
        if abs(diff) >= 3:
            side = "buy" if diff > 0 else "sell"
            q = abs(diff)
            if strong or self.idle >= 2 or abs(diff) > 50:
                market(side, min(q, self.max_qty))
                rem = q - self.max_qty
                if rem > 0:
                    px = bp if side == "buy" else ap
                    limit(side, px, rem)
            else:
                if side == "buy":
                    px = bp + tick if spread_ticks > 1 else bp
                else:
                    px = ap - tick if spread_ticks > 1 else ap
                limit(side, px, min(q, self.max_qty))
                # small opposite-side quote to capture spread while waiting
                opp = "sell" if side == "buy" else "buy"
                opx = ap if side == "buy" else bp
                limit(opp, opx, 2)
        else:
            # near target: two-sided small quotes; force a tiny trade if idle
            if self.idle >= 2:
                if abs(pos) >= self.max_pos - 2:
                    d = -1 if pos > 0 else 1
                else:
                    d = 1 if diff > 0 else (-1 if diff < 0 else self.dither_dir)
                    self.dither_dir = -self.dither_dir
                market("buy" if d > 0 else "sell", 2)
            else:
                limit("buy", bp, 3)
                limit("sell", ap, 3)

        return orders[: self.max_orders]
