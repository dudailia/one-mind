# Strategy: Liquidity-shock resilience trader that fades the volatility-normalized mid moves made while the book is stressed (spread wider and top-5 depth thinner than their running norms), residualized online against short-term momentum and a long-EWMA mean-reversion z-score, and trades toward the resulting target with touch-pegged limits plus market orders on large gaps or idleness.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # liquidity norms
        self.sp_m = None
        self.sp_v = 1e-6
        self.dp_m = None
        self.dp_v = 1.0
        # price state
        self.prev_mid = None
        self.vol = None
        self.long_ewma = None
        self.long_var = None
        self.rets = []
        # stress-weighted move accumulator
        self.S = 0.0
        # RLS orthogonalization (features: short momentum, long z-score, bias)
        self.nf = 3
        self.beta = np.zeros(self.nf)
        self.P = np.eye(self.nf) * 10.0
        self.lam = 0.995
        self.e_var = 1.0
        # execution state
        self.last_pos = 0
        self.idle = 0
        self.n = 0
        self.dither = 0.0

    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = float(obs.get("mid", 0.0))
        bb = float(obs.get("best_bid", mid))
        ba = float(obs.get("best_ask", mid))
        spread = float(obs.get("spread", ba - bb))
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []
        pos = int(obs.get("position", 0))
        if mid <= 0 or not math.isfinite(mid):
            return []

        # idle tracking
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos
        self.n += 1

        depth = float(sum(q for _, q in bids[:5]) + sum(q for _, q in asks[:5]))

        # ---- liquidity norms (EWMA mean/var) ----
        a = 0.03
        if self.sp_m is None:
            self.sp_m = spread
            self.dp_m = depth
            self.sp_v = max(self.tick * self.tick, 1e-8)
            self.dp_v = max(depth * depth * 0.04, 1.0)
        sz = (spread - self.sp_m) / math.sqrt(self.sp_v + 1e-12)
        dz = (depth - self.dp_m) / math.sqrt(self.dp_v + 1e-12)
        self.sp_v = (1 - a) * self.sp_v + a * (spread - self.sp_m) ** 2
        self.sp_m = (1 - a) * self.sp_m + a * spread
        self.dp_v = (1 - a) * self.dp_v + a * (depth - self.dp_m) ** 2
        self.dp_m = (1 - a) * self.dp_m + a * depth
        sz = max(-4.0, min(4.0, sz))
        dz = max(-4.0, min(4.0, dz))

        # ---- price state ----
        if self.prev_mid is None:
            self.prev_mid = mid
            self.long_ewma = mid
            self.long_var = (mid * 0.001) ** 2
            self.vol = mid * 0.0005
        r = mid - self.prev_mid
        self.prev_mid = mid
        self.vol = math.sqrt(0.95 * self.vol ** 2 + 0.05 * r * r) + 1e-9
        rn = max(-5.0, min(5.0, r / self.vol))
        self.rets.append(rn)
        if len(self.rets) > 3:
            self.rets.pop(0)

        dev = mid - self.long_ewma
        self.long_var = 0.99 * self.long_var + 0.01 * dev * dev
        self.long_ewma = 0.99 * self.long_ewma + 0.01 * mid
        zlong = max(-4.0, min(4.0, dev / math.sqrt(self.long_var + 1e-12)))

        # ---- stress-weighted move accumulation ----
        stress = max(0.0, sz) + max(0.0, -dz)
        w = math.tanh(0.7 * stress) - 0.25  # calm-book moves get small negative weight
        self.S = 0.9 * self.S + w * rn
        raw = -self.S  # fade moves made when the book was stressed

        # ---- online orthogonalization (RLS) ----
        x = np.array([sum(self.rets), zlong, 1.0])
        pred = float(self.beta @ x)
        e = raw - pred
        Px = self.P @ x
        denom = self.lam + float(x @ Px)
        k = Px / denom
        self.beta = self.beta + k * e
        self.P = (self.P - np.outer(k, Px)) / self.lam
        if not np.all(np.isfinite(self.P)) or np.trace(self.P) > 1e6:
            self.P = np.eye(self.nf) * 10.0
            self.beta = np.zeros(self.nf)
        self.e_var = 0.98 * self.e_var + 0.02 * e * e
        en = e / math.sqrt(self.e_var + 1e-12)

        # ---- target position ----
        if self.n % 15 == 0:
            self.dither = np.random.uniform(-8.0, 8.0)
        if self.n < 20:
            target = self.dither
        else:
            target = self.max_pos * math.tanh(0.8 * en) + self.dither
        target = int(round(max(-self.max_pos, min(self.max_pos, target))))
        diff = target - pos

        orders = []
        side = "buy" if diff > 0 else "sell"
        ad = abs(diff)

        if ad >= 3:
            if ad > 25 or self.idle >= 2 or abs(en) > 2.0:
                rem = ad
                cnt = 0
                while rem > 0 and cnt < min(3, self.max_orders):
                    q = min(self.max_qty, rem)
                    orders.append({"side": side, "type": "market", "qty": int(q)})
                    rem -= q
                    cnt += 1
            else:
                q = min(self.max_qty, ad)
                if side == "buy":
                    px = bb + self.tick if spread > 1.5 * self.tick else bb
                    px = min(px, ba - self.tick) if spread > 1.5 * self.tick else px
                else:
                    px = ba - self.tick if spread > 1.5 * self.tick else ba
                    px = max(px, bb + self.tick) if spread > 1.5 * self.tick else px
                orders.append({"side": side, "type": "limit", "price": self._rt(px), "qty": int(q)})
        else:
            if self.idle >= 2:
                d = diff if diff != 0 else (1 if en > 0 else -1)
                if pos >= self.max_pos:
                    d = -1
                elif pos <= -self.max_pos:
                    d = 1
                s2 = "buy" if d > 0 else "sell"
                orders.append({"side": s2, "type": "market", "qty": int(max(1, min(self.max_qty, abs(d))))})
            else:
                # light two-sided passive quotes to keep turning over
                if pos < self.max_pos:
                    orders.append({"side": "buy", "type": "limit", "price": self._rt(bb), "qty": 2})
                if pos > -self.max_pos:
                    orders.append({"side": "sell", "type": "limit", "price": self._rt(ba), "qty": 2})

        return orders[: self.max_orders]
