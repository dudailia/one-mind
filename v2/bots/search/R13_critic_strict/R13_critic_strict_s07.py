# Strategy: Trades the shape and drift of the deep order book (levels 2-5, distance-weighted depth imbalance and its withdrawal/replenishment over ~10-60 steps), residualized online against top-of-book imbalance, signed trade flow, 5-step return, 240-step z-score and 80-step channel position, steering toward a tanh-sized target with touch-pegged limits and market orders for large gaps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.e_fast = None
        self.e_mid = None
        self.e_slow = None

        self.nf = 6  # const, l1 imbalance, flow, r5, z240, channel position
        self.lam = 0.99
        self.Cff = np.eye(self.nf) * 1e-3
        self.Cfx = np.zeros(self.nf)
        self.res_var = 1e-4
        self.res_ema = 0.0

        self.last_pos = 0
        self.idle = 0
        self.flip = 1

    def _deep_imbalance(self, obs, mid):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        b = 0.0
        a = 0.0
        for i, lvl in enumerate(bids[1:5]):
            p, q = float(lvl[0]), float(lvl[1])
            d = max(1.0, (mid - p) / self.tick)
            b += q / (1.0 + 0.5 * d)
        for i, lvl in enumerate(asks[1:5]):
            p, q = float(lvl[0]), float(lvl[1])
            d = max(1.0, (p - mid) / self.tick)
            a += q / (1.0 + 0.5 * d)
        if b + a <= 0:
            return 0.0
        return (b - a) / (b + a)

    def _factors(self, obs, mid):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        qb = float(bids[0][1]) if bids else 0.0
        qa = float(asks[0][1]) if asks else 0.0
        l1 = (qb - qa) / (qb + qa) if qb + qa > 0 else 0.0

        vols = obs.get("trade_volumes") or []
        recent = vols[-10:]
        if recent:
            tot = sum(abs(float(v)) for v in recent)
            flow = sum(float(v) for v in recent) / tot if tot > 0 else 0.0
        else:
            flow = 0.0

        m = self.mids
        r5 = 0.0
        if len(m) > 5 and m[-6] > 0:
            r5 = math.log(m[-1] / m[-6]) * 100.0

        w = m[-240:]
        z = 0.0
        if len(w) >= 20:
            arr = np.asarray(w)
            sd = arr.std()
            if sd > 1e-9:
                z = (mid - arr.mean()) / sd
        z = max(-4.0, min(4.0, z))

        c = m[-80:]
        ch = 0.0
        if len(c) >= 10:
            hi, lo = max(c), min(c)
            if hi - lo > 1e-9:
                ch = 2.0 * (mid - lo) / (hi - lo) - 1.0

        return np.array([1.0, l1, flow, r5, z, ch])

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        mid = float(obs.get("mid") or 0.0)
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        if mid <= 0 or best_bid is None or best_ask is None:
            return []
        best_bid = float(best_bid)
        best_ask = float(best_ask)

        self.mids.append(mid)
        if len(self.mids) > 300:
            self.mids = self.mids[-300:]

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # Deep-book signal: level plus drift (liquidity withdrawal/replenishment)
        D = self._deep_imbalance(obs, mid)
        if self.e_fast is None:
            self.e_fast = self.e_mid = self.e_slow = D
        self.e_fast += (D - self.e_fast) * (2.0 / 11.0)
        self.e_mid += (D - self.e_mid) * (2.0 / 31.0)
        self.e_slow += (D - self.e_slow) * (2.0 / 61.0)
        x = 0.5 * self.e_mid + 0.8 * (self.e_fast - self.e_slow)

        # Online residualization against other traders' factors
        f = self._factors(obs, mid)
        lam = self.lam
        self.Cff = lam * self.Cff + (1 - lam) * np.outer(f, f)
        self.Cfx = lam * self.Cfx + (1 - lam) * f * x
        beta = np.linalg.solve(self.Cff + np.eye(self.nf) * 1e-4, self.Cfx)
        res = x - float(f @ beta)
        if len(self.mids) < 30:
            res = x - 0.5 * f[1]
        self.res_var = 0.98 * self.res_var + 0.02 * res * res
        sz = res / math.sqrt(self.res_var + 1e-8)
        self.res_ema += (sz - self.res_ema) * 0.5
        sig = self.res_ema

        target = int(round(self.max_pos * math.tanh(sig / 1.5)))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        orders = []
        spread = best_ask - best_bid
        if abs(diff) >= 25:
            q = min(self.max_qty, abs(diff))
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": q})
            rem = abs(diff) - q
            if rem > 0:
                q2 = min(self.max_qty, rem)
                if diff > 0:
                    orders.append({"side": "buy", "type": "limit", "price": round(best_bid, 2), "qty": q2})
                else:
                    orders.append({"side": "sell", "type": "limit", "price": round(best_ask, 2), "qty": q2})
        elif diff != 0:
            q = min(self.max_qty, abs(diff))
            if diff > 0:
                px = best_bid + self.tick if spread > 1.5 * self.tick else best_bid
                orders.append({"side": "buy", "type": "limit", "price": round(px, 2), "qty": q})
            else:
                px = best_ask - self.tick if spread > 1.5 * self.tick else best_ask
                orders.append({"side": "sell", "type": "limit", "price": round(px, 2), "qty": q})

        # Activity guarantee: nudge with a small market order if idle
        if self.idle >= 2:
            if diff > 0:
                side = "buy"
            elif diff < 0:
                side = "sell"
            else:
                if pos >= self.max_pos:
                    side = "sell"
                elif pos <= -self.max_pos:
                    side = "buy"
                else:
                    side = "buy" if self.flip > 0 else "sell"
                    self.flip = -self.flip
            if (side == "buy" and pos < self.max_pos) or (side == "sell" and pos > -self.max_pos):
                orders.append({"side": side, "type": "market", "qty": 1})

        return orders[: self.max_orders]
