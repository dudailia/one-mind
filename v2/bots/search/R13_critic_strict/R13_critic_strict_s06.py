# Strategy: Follows the dynamic order-flow-imbalance of top-of-book queue changes (Cont-style OFI accumulated over ~10 steps), residualized online against static book imbalance, signed trade flow, the 5-step return and the 240-step price z-score, and steers toward a smoothed target with passive limits, market orders on large gaps, and forced small trades when idle.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.prev_bb = None
        self.prev_ba = None
        self.prev_qb = None
        self.prev_qa = None
        self.ofi_hist = []
        self.ofi_var = 1.0
        self.ret_var = 1e-8
        self.nf = 5
        self.lam = 0.995
        self.Sxx = np.eye(self.nf) * 1e-2
        self.Sxy = np.zeros(self.nf)
        self.target_s = 0.0
        self.last_pos = 0
        self.idle = 0
        self.n = 0

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        self.n += 1
        mid = float(obs.get("mid", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = float(obs.get("best_bid", mid - self.tick) or (mid - self.tick))
        ba = float(obs.get("best_ask", mid + self.tick) or (mid + self.tick))
        qb = float(bids[0][1]) if len(bids) > 0 else 0.0
        qa = float(asks[0][1]) if len(asks) > 0 else 0.0
        if mid <= 0:
            mid = 0.5 * (bb + ba) if bb > 0 and ba > 0 else 1.0

        # activity tracking
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # Cont-style order flow imbalance from top-of-book changes
        ofi = 0.0
        if self.prev_bb is not None:
            e_b = 0.0
            if bb >= self.prev_bb:
                e_b += qb
            if bb <= self.prev_bb:
                e_b -= self.prev_qb
            e_a = 0.0
            if ba <= self.prev_ba:
                e_a += qa
            if ba >= self.prev_ba:
                e_a -= self.prev_qa
            ofi = e_b - e_a
        self.prev_bb, self.prev_ba, self.prev_qb, self.prev_qa = bb, ba, qb, qa

        self.ofi_hist.append(ofi)
        if len(self.ofi_hist) > 50:
            self.ofi_hist = self.ofi_hist[-50:]
        ofi10 = sum(self.ofi_hist[-10:])
        self.ofi_var = 0.98 * self.ofi_var + 0.02 * ofi10 * ofi10
        ofi_n = ofi10 / math.sqrt(self.ofi_var + 1e-9)
        ofi_n = max(-5.0, min(5.0, ofi_n))

        # mid history
        self.mids.append(mid)
        if len(self.mids) > 300:
            self.mids = self.mids[-300:]
        if len(self.mids) >= 2:
            r1 = math.log(self.mids[-1] / self.mids[-2]) if self.mids[-2] > 0 else 0.0
            self.ret_var = 0.98 * self.ret_var + 0.02 * r1 * r1
        vol1 = math.sqrt(self.ret_var + 1e-12)

        # nuisance features to residualize against
        sb = sum(float(q) for _, q in bids[:3])
        sa = sum(float(q) for _, q in asks[:3])
        imb = (sb - sa) / (sb + sa) if (sb + sa) > 0 else 0.0
        tv = obs.get("trade_volumes") or []
        recent = tv[-10:]
        tot = sum(abs(float(v)) for v in recent)
        flow = sum(float(v) for v in recent) / (tot + 1.0)
        if len(self.mids) >= 6 and self.mids[-6] > 0:
            ret5 = math.log(mid / self.mids[-6]) / (vol1 * math.sqrt(5.0) + 1e-12)
            ret5 = max(-5.0, min(5.0, ret5))
        else:
            ret5 = 0.0
        w = self.mids[-240:]
        if len(w) >= 30:
            arr = np.asarray(w)
            sd = float(arr.std())
            z = (mid - float(arr.mean())) / sd if sd > 1e-9 else 0.0
            z = max(-5.0, min(5.0, z))
        else:
            z = 0.0

        x = np.array([1.0, imb, flow, ret5, z])
        self.Sxx = self.lam * self.Sxx + np.outer(x, x)
        self.Sxy = self.lam * self.Sxy + x * ofi_n

        resid = ofi_n
        if self.n > 50:
            try:
                beta = np.linalg.solve(self.Sxx + np.eye(self.nf) * 1e-2, self.Sxy)
                resid = ofi_n - float(x @ beta)
            except Exception:
                resid = ofi_n
        resid = max(-5.0, min(5.0, resid))

        raw = self.max_pos * math.tanh(0.7 * resid)
        self.target_s = 0.75 * self.target_s + 0.25 * raw
        tgt = int(round(max(-self.max_pos, min(self.max_pos, self.target_s))))
        delta = tgt - pos

        orders = []
        used_market = False
        if abs(delta) >= 12:
            q = min(self.max_qty, abs(delta))
            orders.append({"side": "buy" if delta > 0 else "sell", "type": "market", "qty": int(q)})
            used_market = True
            rem = abs(delta) - q
            if rem > 0:
                q2 = min(self.max_qty, rem)
                if delta > 0:
                    px = bb + self.tick if (ba - bb) > 1.5 * self.tick else bb
                    orders.append({"side": "buy", "type": "limit", "price": self._rp(px), "qty": int(q2)})
                else:
                    px = ba - self.tick if (ba - bb) > 1.5 * self.tick else ba
                    orders.append({"side": "sell", "type": "limit", "price": self._rp(px), "qty": int(q2)})
        elif abs(delta) >= 1:
            q = min(self.max_qty, abs(delta))
            if delta > 0:
                px = bb + self.tick if (ba - bb) > 1.5 * self.tick else bb
                orders.append({"side": "buy", "type": "limit", "price": self._rp(px), "qty": int(q)})
            else:
                px = ba - self.tick if (ba - bb) > 1.5 * self.tick else ba
                orders.append({"side": "sell", "type": "limit", "price": self._rp(px), "qty": int(q)})

        # forced activity when idle
        if self.idle >= 2 and not used_market:
            if delta != 0:
                d = 1 if delta > 0 else -1
                q = max(1, min(3, abs(delta)))
            else:
                d = 1 if resid >= 0 else -1
                q = 1
            if pos + d * q > self.max_pos or pos + d * q < -self.max_pos:
                d = -d
                q = 1
            orders.append({"side": "buy" if d > 0 else "sell", "type": "market", "qty": int(q)})

        return orders[: self.max_orders]
