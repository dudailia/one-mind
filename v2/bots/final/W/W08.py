# Strategy: Trend-orthogonal liquidity-shape trader that measures the bid/ask cost-to-walk asymmetry of the 5-level book, regresses out the part explained by the mid's fast/slow EMA spread and 5-step return over a rolling ~200-step window, and trades only the short-lived (~4-step) residual book pressure with passive touch orders and small catch-up market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.depths = (15.0, 40.0)
        # trend proxies (only used to strip trend-explained book pressure)
        self.ef = None
        self.es = None
        self.a_f = 2.0 / (8.0 + 1.0)
        self.a_s = 2.0 / (40.0 + 1.0)
        self.vol = None
        self.mids = []
        # regression history
        self.S = []
        self.T = []
        self.R = []
        self.reg_len = 200
        # residual smoothing and normalisation
        self.res_ema = None
        self.a_r = 2.0 / (4.0 + 1.0)
        self.rhist = []
        self.rhist_len = 150
        self.last_pos = None
        self.idle = 0

    def _walk(self, levels, q, ref):
        remaining = q
        cost = 0.0
        last_d = 0.0
        for lv in levels:
            try:
                p = float(lv[0])
                s = float(lv[1])
            except Exception:
                continue
            if s <= 0:
                continue
            d = abs(p - ref) / self.tick
            last_d = d
            take = s if s < remaining else remaining
            cost += take * d
            remaining -= take
            if remaining <= 0:
                break
        if remaining > 0:
            cost += remaining * (last_d + 3.0)
        return cost / q

    def _raw(self, bids, asks, mid):
        vals = []
        for q in self.depths:
            wa = self._walk(asks, q, mid)
            wb = self._walk(bids, q, mid)
            den = wa + wb
            if den > 1e-9:
                vals.append((wa - wb) / den)
        if not vals:
            return None
        return float(np.mean(vals))

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        pos = int(obs.get("position", 0) or 0)
        if self.last_pos is None or pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)
        if best_bid <= 0 or best_ask <= 0 or best_ask <= best_bid or not bids or not asks:
            return []
        mid = float(obs.get("mid", 0.0) or 0.0)
        if mid <= 0:
            mid = 0.5 * (best_bid + best_ask)

        # trend state
        if self.mids:
            dm = abs(mid - self.mids[-1])
            self.vol = dm if self.vol is None else self.vol + 0.05 * (dm - self.vol)
        self.mids.append(mid)
        if len(self.mids) > 20:
            self.mids.pop(0)
        self.ef = mid if self.ef is None else self.ef + self.a_f * (mid - self.ef)
        self.es = mid if self.es is None else self.es + self.a_s * (mid - self.es)
        v = max(self.vol if self.vol is not None else self.tick, 0.5 * self.tick)
        t_feat = (self.ef - self.es) / v
        r5 = (mid - self.mids[-6]) / v if len(self.mids) >= 6 else 0.0

        s = self._raw(bids, asks, mid)
        if s is None:
            return []
        self.S.append(s)
        self.T.append(t_feat)
        self.R.append(r5)
        if len(self.S) > self.reg_len:
            self.S.pop(0)
            self.T.pop(0)
            self.R.pop(0)

        # residualise book asymmetry against trend features
        n = len(self.S)
        Sa = np.asarray(self.S)
        ms = float(Sa.mean())
        if n >= 40:
            X = np.column_stack((np.asarray(self.T), np.asarray(self.R)))
            mx = X.mean(axis=0)
            Xc = X - mx
            yc = Sa - ms
            A = Xc.T @ Xc + 1e-3 * n * np.eye(2)
            b = Xc.T @ yc
            beta = np.linalg.solve(A, b)
            resid = (s - ms) - float((np.array([t_feat, r5]) - mx) @ beta)
        else:
            resid = s - ms

        self.res_ema = resid if self.res_ema is None else self.res_ema + self.a_r * (resid - self.res_ema)
        self.rhist.append(self.res_ema)
        if len(self.rhist) > self.rhist_len:
            self.rhist.pop(0)

        if len(self.rhist) >= 30:
            arr = np.asarray(self.rhist)
            sd = float(arr.std())
            if sd < 1e-6:
                sd = 1e-6
            z = (self.res_ema - float(arr.mean())) / sd
        else:
            z = self.res_ema / 0.1

        conv = math.tanh(z / 1.2)
        target = int(round(conv * 0.8 * self.max_pos))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        spread_ticks = int(round((best_ask - best_bid) / self.tick))
        orders = []

        if self.idle >= 2:
            if diff != 0:
                direction = 1 if diff > 0 else -1
            else:
                direction = 1 if conv > 0 else (-1 if conv < 0 else (-1 if pos > 0 else 1))
                if abs(pos + direction) > self.max_pos:
                    direction = -direction
            q = min(self.max_q, max(1, min(3, abs(diff) if diff != 0 else 1)))
            orders.append({"side": "buy" if direction > 0 else "sell",
                           "type": "market", "qty": int(q)})
            if diff != 0:
                diff -= direction * q
                if diff == 0 or (diff > 0) != (direction > 0):
                    return orders

        if diff == 0:
            return orders

        side = "buy" if diff > 0 else "sell"
        need = abs(diff)

        if need >= 25 and len(orders) < self.max_orders:
            q = min(self.max_q, need // 3)
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": int(q)})
                need -= q

        while need > 0 and len(orders) < min(4, self.max_orders):
            q = min(self.max_q, need)
            if side == "buy":
                px = best_bid + self.tick if spread_ticks >= 2 else best_bid
            else:
                px = best_ask - self.tick if spread_ticks >= 2 else best_ask
            px = round(round(px / self.tick) * self.tick, 2)
            orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
            need -= q

        return orders
