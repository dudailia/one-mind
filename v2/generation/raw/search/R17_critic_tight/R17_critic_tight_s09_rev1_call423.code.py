# Strategy: Slow price-impact residual fader that estimates a Kyle-lambda online, accumulates the mid moves that trade flow does not explain, removes the parts explained by book imbalance, trade flow, short momentum and long-EWMA reversion, and moves toward a contrarian target using market orders only.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_trades = []
        self.prev_mid = None
        self.mids = []

        # Kyle-lambda online regression (dm on new signed flow)
        self.lam_decay = 0.995
        self.sxy = 0.0
        self.sxx = 1e-6
        self.lam = 0.0

        self.res_var = 1e-6
        self.step_var = 1e-6

        # slow accumulation of unexplained (quote-driven) moves
        self.sig = 0.0
        self.sig_alpha = 0.04

        # long EWMA anchor
        self.ema = None
        self.ema_alpha = 0.01
        self.dev_var = 1e-6

        # short trade-flow EWMA (feature to strip out)
        self.tf = 0.0
        self.tf_var = 1.0

        # online orthogonalization: sig ~ beta . [obi, depth_obi, tfz, r3z, ez]
        self.nf = 5
        self.ortho_decay = 0.995
        self.A = np.eye(self.nf) * 1.0
        self.b = np.zeros(self.nf)

        self.out_var = 1.0
        self.target_s = 0.0

        self.idle = 0
        self.last_pos = 0
        self.dither = 0.0

    def _count_new(self, cur):
        prev = self.prev_trades
        n = len(cur)
        if not prev:
            return n
        lp = len(prev)
        for k in range(0, lp + 1):
            overlap = lp - k
            if overlap > n:
                continue
            if overlap == 0:
                return n
            if prev[k:] == cur[:overlap]:
                return n - overlap
        return n

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        tp = obs.get("trade_prices", []) or []
        tv = obs.get("trade_volumes", []) or []
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []
        if mid <= 0 or not math.isfinite(mid):
            return []

        # new signed trade flow
        cur = list(zip([float(p) for p in tp], [float(v) for v in tv]))
        nnew = self._count_new(cur) if cur else 0
        flow = 0.0
        if nnew > 0:
            for _, v in cur[-nnew:]:
                flow += v
        self.prev_trades = cur

        # book imbalance features (to be stripped out)
        try:
            b1 = float(bids[0][1]) if bids else 0.0
            a1 = float(asks[0][1]) if asks else 0.0
            obi = (b1 - a1) / (b1 + a1) if (b1 + a1) > 0 else 0.0
            bd = sum(float(q) for _, q in bids[:3])
            ad_ = sum(float(q) for _, q in asks[:3])
            dobi = (bd - ad_) / (bd + ad_) if (bd + ad_) > 0 else 0.0
        except Exception:
            obi, dobi = 0.0, 0.0

        # short trade-flow EWMA
        self.tf = 0.7 * self.tf + 0.3 * flow
        self.tf_var = 0.98 * self.tf_var + 0.02 * self.tf * self.tf
        tfz = self.tf / math.sqrt(self.tf_var + 1e-9)
        tfz = max(-5.0, min(5.0, tfz))

        # long EWMA anchor
        if self.ema is None:
            self.ema = mid
        dev = mid - self.ema
        self.dev_var = 0.99 * self.dev_var + 0.01 * dev * dev
        self.ema += self.ema_alpha * (mid - self.ema)
        ez = dev / math.sqrt(self.dev_var + 1e-12)
        ez = max(-5.0, min(5.0, ez))

        self.mids.append(mid)
        if len(self.mids) > 10:
            self.mids.pop(0)

        if self.prev_mid is not None:
            dm = mid - self.prev_mid
            self.step_var = 0.98 * self.step_var + 0.02 * dm * dm
            resid = dm - self.lam * flow
            self.sxy = self.lam_decay * self.sxy + flow * dm
            self.sxx = self.lam_decay * self.sxx + flow * flow
            self.lam = max(0.0, self.sxy / (self.sxx + 1e-9))
            self.res_var = 0.99 * self.res_var + 0.01 * resid * resid
            rn = resid / math.sqrt(self.res_var + 1e-12)
            rn = max(-4.0, min(4.0, rn))
            self.sig = (1 - self.sig_alpha) * self.sig + self.sig_alpha * rn
        self.prev_mid = mid

        if len(self.mids) >= 4:
            r3 = self.mids[-1] - self.mids[-4]
            r3z = r3 / (math.sqrt(self.step_var * 3.0) + 1e-12)
        else:
            r3z = 0.0
        r3z = max(-5.0, min(5.0, r3z))

        x = np.array([obi, dobi, tfz, r3z, ez])
        self.A = self.ortho_decay * self.A + np.outer(x, x) + np.eye(self.nf) * 0.005
        self.b = self.ortho_decay * self.b + x * self.sig
        try:
            beta = np.linalg.solve(self.A, self.b)
        except Exception:
            beta = np.zeros(self.nf)
        s_res = self.sig - float(beta @ x)
        self.out_var = 0.99 * self.out_var + 0.01 * s_res * s_res
        z = s_res / math.sqrt(self.out_var + 1e-9)

        self.dither = 0.92 * self.dither + 0.08 * np.random.randn()

        step = int(obs.get("step", 0))
        if step < 30:
            raw = 12.0 * self.dither
        else:
            raw = -65.0 * math.tanh(z / 1.3) + 12.0 * self.dither
        # slow target smoothing: a different timescale from fast quoting strategies
        self.target_s = 0.85 * self.target_s + 0.15 * raw
        target = int(round(self.target_s))
        target = max(-self.max_pos, min(self.max_pos, target))

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        def clip_qty(q, side):
            q = min(int(q), self.max_qty)
            if side == "buy":
                q = min(q, self.max_pos - pos)
            else:
                q = min(q, self.max_pos + pos)
            return max(0, q)

        orders = []
        diff = target - pos
        ad = abs(diff)
        side = "buy" if diff > 0 else "sell"

        if ad >= 2:
            q = clip_qty(min(ad, 6), side)
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": q})
        elif self.idle >= 2:
            if ad >= 1:
                fs = side
            else:
                fs = "buy" if np.random.rand() < 0.5 else "sell"
            q = clip_qty(1, fs)
            if q <= 0:
                fs = "sell" if fs == "buy" else "buy"
                q = clip_qty(1, fs)
            if q > 0:
                orders.append({"side": fs, "type": "market", "qty": q})

        return orders[: self.max_orders]
