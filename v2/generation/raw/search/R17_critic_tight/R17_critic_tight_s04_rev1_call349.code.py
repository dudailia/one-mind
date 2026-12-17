# Strategy: Order-flow divergence trader that targets a position from the medium-horizon signed-trade-volume imbalance not yet reflected in price, plus deep-book (levels 2-5) depth asymmetry, orthogonalized online against a mid-vs-EWMA mean-reversion proxy, and trades toward that target with marketable orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.n = 0
        # slow anchor (used only to build the proxy we orthogonalize against)
        self.anchor = None
        self.dev_var = 1e-6
        # flow-vs-return regression stats
        self.a_reg = 1.0 / 200.0
        self.m_imb = 0.0
        self.m_ret = 0.0
        self.v_ret = 1.0
        self.c_ir = 0.0
        self.v_res = 0.05
        # deep book stats
        self.deep_s = 0.0
        self.m_deep = 0.0
        self.v_deep = 0.05
        # orthogonalization stats
        self.a_orth = 1.0 / 250.0
        self.m_s = 0.0
        self.m_c = 0.0
        self.v_c = 1.0
        self.c_sc = 0.0
        # smoothed signal
        self.sig = 0.0
        self.ref = None
        self.last_pos = 0
        self.idle = 0
        self.parity = 1

    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")
        ok_bb = bb is not None and math.isfinite(bb) and bb > 0
        ok_ba = ba is not None and math.isfinite(ba) and ba > 0
        if mid is None or not math.isfinite(mid) or mid <= 0:
            if ok_bb and ok_ba:
                mid = 0.5 * (bb + ba)
            elif self.anchor is not None:
                mid = self.anchor
            else:
                return []
        mid = float(mid)
        if not ok_bb:
            bb = mid - self.tick
        if not ok_ba:
            ba = mid + self.tick
        if ba <= bb:
            ba = bb + self.tick
        self.n += 1

        tp = list(obs.get("trade_prices") or [])
        tv = list(obs.get("trade_volumes") or [])
        k = min(len(tp), len(tv))
        tp = tp[len(tp) - k:]
        tv = tv[len(tv) - k:]

        # reference price estimate (exchange band)
        px = float(np.mean(tp[-10:])) if k > 0 else mid
        if not math.isfinite(px) or px <= 0:
            px = mid
        if self.ref is None:
            self.ref = px
        else:
            self.ref += (px - self.ref) / 300.0

        # --- contrarian proxy c = -z(mid - slow EWMA) ---
        if self.anchor is None:
            self.anchor = mid
        dev = mid - self.anchor
        self.dev_var += (dev * dev - self.dev_var) / 150.0
        self.anchor += (mid - self.anchor) / 150.0
        c = -dev / math.sqrt(max(self.dev_var, 1e-10))
        c = max(-4.0, min(4.0, c))

        # --- flow imbalance over the trade window and its price response ---
        if k >= 5:
            va = np.asarray(tv, dtype=float)
            pa = np.asarray(tp, dtype=float)
            tot = float(np.sum(np.abs(va)))
            imb = float(np.sum(va)) / tot if tot > 0 else 0.0
            dp = np.diff(pa)
            sd = float(np.std(dp)) if len(dp) > 1 else 0.0
            ret = (pa[-1] - pa[0]) / (sd * math.sqrt(len(dp)) + 1e-9) if sd > 0 else 0.0
            ret = max(-5.0, min(5.0, ret))
        else:
            imb = 0.0
            ret = 0.0
        a = self.a_reg
        self.m_imb += a * (imb - self.m_imb)
        self.m_ret += a * (ret - self.m_ret)
        di = imb - self.m_imb
        dr = ret - self.m_ret
        self.v_ret += a * (dr * dr - self.v_ret)
        self.c_ir += a * (di * dr - self.c_ir)
        beta = self.c_ir / max(self.v_ret, 1e-6)
        res = di - beta * dr
        self.v_res += a * (res * res - self.v_res)
        res_z = res / math.sqrt(max(self.v_res, 1e-8))

        # --- deep book asymmetry (levels 2-5, skipping the touch) ---
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = sum(float(q) for _, q in bids[1:5]) if len(bids) > 1 else 0.0
        aq = sum(float(q) for _, q in asks[1:5]) if len(asks) > 1 else 0.0
        deep = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0
        self.deep_s += 0.1 * (deep - self.deep_s)
        self.m_deep += a * (self.deep_s - self.m_deep)
        dd = self.deep_s - self.m_deep
        self.v_deep += a * (dd * dd - self.v_deep)
        deep_z = dd / math.sqrt(max(self.v_deep, 1e-8))

        raw = 0.7 * math.tanh(res_z / 1.5) + 0.3 * math.tanh(deep_z / 1.5)

        # --- orthogonalize against the contrarian proxy ---
        b = self.a_orth
        self.m_s += b * (raw - self.m_s)
        self.m_c += b * (c - self.m_c)
        dc = c - self.m_c
        ds = raw - self.m_s
        self.v_c += b * (dc * dc - self.v_c)
        self.c_sc += b * (ds * dc - self.c_sc)
        g = self.c_sc / max(self.v_c, 1e-6)
        s = raw - g * dc
        if not math.isfinite(s):
            s = 0.0
        s = max(-1.0, min(1.0, s))
        self.sig += 0.2 * (s - self.sig)
        signal = self.sig if self.n > 20 else 0.0

        pos = int(obs.get("position", 0))
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        target = int(round(max(-1.0, min(1.0, 1.6 * signal)) * 0.8 * self.maxp))
        bdev = (mid - self.ref) / self.ref if self.ref > 0 else 0.0
        if bdev > 0.035 and target > 0:
            target = int(target * max(0.0, (0.05 - bdev) / 0.015))
        elif bdev < -0.035 and target < 0:
            target = int(target * max(0.0, (0.05 + bdev) / 0.015))
        target = max(-self.maxp, min(self.maxp, target))
        diff = target - pos

        if self.idle >= 2 and abs(diff) < 3:
            if signal > 0.02:
                d = 1
            elif signal < -0.02:
                d = -1
            else:
                d = -1 if pos > 0 else (1 if pos < 0 else self.parity)
                self.parity = -self.parity
            if abs(pos + 3 * d) > self.maxp:
                d = -d
            diff = 3 * d

        orders = []
        if abs(diff) >= 3:
            side = "buy" if diff > 0 else "sell"
            q = int(min(abs(diff), self.maxq))
            if abs(diff) >= 8 or self.idle >= 2:
                orders.append({"side": side, "type": "market", "qty": q})
            else:
                price = self._rt(ba) if side == "buy" else self._rt(bb)
                orders.append({"side": side, "type": "limit", "price": price, "qty": q})
            rem = abs(diff) - q
            if rem > 0 and len(orders) < self.maxo:
                price = self._rt(bb) if side == "buy" else self._rt(ba)
                orders.append({"side": side, "type": "limit", "price": price,
                               "qty": int(min(rem, self.maxq))})
        else:
            if signal > 0.03 and pos + 2 <= self.maxp:
                orders.append({"side": "buy", "type": "limit", "price": self._rt(bb), "qty": 2})
            elif signal < -0.03 and pos - 2 >= -self.maxp:
                orders.append({"side": "sell", "type": "limit", "price": self._rt(ba), "qty": 2})

        return orders[: self.maxo]
