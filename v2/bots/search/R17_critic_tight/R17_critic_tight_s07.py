# Strategy: Aggressive event-flow trader that targets a position from a short-horizon Cont order-flow-imbalance signal (quote price/size changes between steps), residualized online against top-of-book imbalance, recent trade flow and a long-EWMA mean-reversion z-score, decorrelated again at the target level from that z-score, blended with a slow random component, and executed with marketable orders so passive fills never build contrarian inventory.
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

        self.ofi_scale = 1.0
        self.ofi_ema = 0.0
        self.a_ofi = 0.25          # short horizon (~4 steps)

        # long EWMA anchor (used only as a control to remove)
        self.mid_ema = None
        self.dev_var = 1e-4
        self.a_long = 0.01

        # online orthogonalization against [imb, flow, mr_z]
        self.lam = 0.995
        self.Sxx = np.eye(3) * 1.0
        self.Sxy = np.zeros(3)

        self.res_var = 1.0
        self.sig_ema = 0.0

        # target-level decorrelation from mr_z
        self.lam2 = 0.99
        self.Czz = 1.0
        self.Ctz = 0.0

        self.rnd = 0.0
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
        mid = 0.5 * (bp + ap)

        # --- Cont order-flow imbalance ---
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

        # --- long-EWMA mean-reversion z-score (control) ---
        if self.mid_ema is None:
            self.mid_ema = mid
        dev = mid - self.mid_ema
        self.dev_var = (1 - self.a_long) * self.dev_var + self.a_long * dev * dev
        self.mid_ema = (1 - self.a_long) * self.mid_ema + self.a_long * mid
        mr_z = dev / math.sqrt(self.dev_var + 1e-12)
        mr_z = max(-4.0, min(4.0, mr_z))

        # --- other controls ---
        imb = (bq - aq) / (bq + aq + 1e-9)
        tv = obs.get("trade_volumes") or []
        recent = tv[-10:]
        if recent:
            tot = sum(abs(float(v)) for v in recent)
            flow = sum(float(v) for v in recent) / (tot + 1e-9)
        else:
            flow = 0.0
        x = np.array([imb, flow, mr_z])

        self.Sxx = self.lam * self.Sxx + np.outer(x, x)
        self.Sxy = self.lam * self.Sxy + x * self.ofi_ema
        try:
            beta = np.linalg.solve(self.Sxx + 1e-3 * np.eye(3), self.Sxy)
        except Exception:
            beta = np.zeros(3)
        resid = self.ofi_ema - float(beta @ x)

        self.res_var = 0.98 * self.res_var + 0.02 * resid * resid
        z = resid / math.sqrt(self.res_var + 1e-9)
        z = max(-3.0, min(3.0, z))
        self.sig_ema = 0.5 * self.sig_ema + 0.5 * z

        # slow random component to diversify
        self.rnd = 0.97 * self.rnd + math.sqrt(1 - 0.97 ** 2) * float(np.random.randn())

        tgt_raw = 0.75 * max(-1.0, min(1.0, self.sig_ema / 1.8)) + 0.25 * max(-1.0, min(1.0, self.rnd / 2.0))

        # remove any residual linear dependence on mr_z at the target level
        self.Czz = self.lam2 * self.Czz + mr_z * mr_z
        self.Ctz = self.lam2 * self.Ctz + tgt_raw * mr_z
        b = self.Ctz / (self.Czz + 1e-6)
        tgt = tgt_raw - b * mr_z
        tgt = max(-1.0, min(1.0, tgt))

        target = int(round(tgt * self.max_pos))
        diff = target - pos

        orders = []

        def limit(side, price, q):
            q = self._clip_qty(q)
            if q > 0:
                orders.append({"side": side, "type": "limit",
                               "price": round(price, 2), "qty": q})

        def market(side, q):
            q = self._clip_qty(q)
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": q})

        if abs(diff) >= 3:
            side = "buy" if diff > 0 else "sell"
            q = abs(diff)
            if q > 6 or self.idle >= 2:
                market(side, min(q, self.max_qty))
                rem = q - self.max_qty
                if rem > 0:
                    # marketable limit at opposite touch for the remainder
                    limit(side, ap if side == "buy" else bp, rem)
            else:
                # marketable limit at the opposite touch (aggressive, price-capped)
                limit(side, ap if side == "buy" else bp, q)
        else:
            if self.idle >= 2:
                if abs(pos) >= self.max_pos - 2:
                    d = -1 if pos > 0 else 1
                else:
                    d = 1 if diff > 0 else (-1 if diff < 0 else self.dither_dir)
                    self.dither_dir = -self.dither_dir
                market("buy" if d > 0 else "sell", 2)

        return orders[: self.max_orders]
