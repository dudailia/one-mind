# Strategy: Trades the part of price movement that order flow does not explain (flow-residual minus flow-driven impact), explicitly orthogonalized against recent trend and moving-average deviation, executed by stepping one tick in front of deep order-book walls and topping up with small market orders to stay active.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_pairs = []
        self.first = True
        self.last_mid = None
        self.last_pos = None
        self.idle = 0
        self.alt = 1

        self.flows = []
        self.dms = []
        self.mids = []

        self.a = 0.15
        self.se = 0.0
        self.sf = 0.0
        self.m = 0.0

        self.h_se = []
        self.h_sf = []
        self.h_m = []
        self.h_d = []

        self.hist_len = 200
        self.last_sig = 0.0

    # ---------- helpers ----------
    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _new_flow(self, tp, tv):
        pairs = list(zip(tp, tv))
        if self.first:
            self.first = False
            self.prev_pairs = pairs
            return 0.0
        prev = self.prev_pairs
        n = len(pairs)
        m = len(prev)
        new = pairs
        for s in range(0, m + 1):
            overlap = m - s
            if overlap <= 0:
                new = pairs
                break
            if overlap <= n and prev[s:] == pairs[:overlap]:
                new = pairs[overlap:]
                break
        self.prev_pairs = pairs
        f = 0.0
        for _, v in new:
            try:
                f += float(v)
            except Exception:
                pass
        return f

    @staticmethod
    def _push(lst, x, n):
        lst.append(x)
        if len(lst) > n:
            del lst[0]

    def _wall_front(self, levels, is_bid, best_bid, best_ask):
        # Price one tick in front of the largest visible resting order cluster.
        if not levels:
            return None
        try:
            qs = [float(q) for _, q in levels]
            ps = [float(p) for p, _ in levels]
        except Exception:
            return None
        if len(qs) >= 3:
            k = int(np.argmax(qs))
            med = float(np.median(qs))
            if qs[k] >= 1.5 * max(med, 1e-9) and k > 0:
                if is_bid:
                    p = ps[k] + self.tick
                    p = min(p, best_ask - self.tick)
                    p = max(p, ps[k])
                else:
                    p = ps[k] - self.tick
                    p = max(p, best_bid + self.tick)
                    p = min(p, ps[k])
                return p
        return ps[0]

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        if not math.isfinite(mid) or mid <= 0:
            mid = self.last_mid if self.last_mid else 0.0
        if mid <= 0:
            return []
        pos = int(obs.get("position", 0) or 0)

        # idle tracking
        if self.last_pos is None or pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # flow and mid change
        tp = obs.get("trade_prices", []) or []
        tv = obs.get("trade_volumes", []) or []
        f = self._new_flow(tp, tv)
        dm = (mid - self.last_mid) if self.last_mid is not None else 0.0
        self.last_mid = mid
        self._push(self.flows, f, 300)
        self._push(self.dms, dm, 300)
        self._push(self.mids, mid, 400)

        # price-impact coefficient (Kyle-lambda style)
        lam = 0.0
        if len(self.flows) >= 20:
            fa = np.asarray(self.flows[-200:], dtype=float)
            da = np.asarray(self.dms[-200:], dtype=float)
            den = float(np.dot(fa, fa))
            if den > 1e-9:
                lam = max(0.0, float(np.dot(fa, da)) / den)

        e = dm - lam * f          # unexplained (quote-driven) move
        lf = lam * f              # flow-explained move
        a = self.a
        self.se = (1 - a) * self.se + a * e
        self.sf = (1 - a) * self.sf + a * lf
        self.m = (1 - a) * self.m + a * dm
        w = self.mids[-20:]
        d = mid - (sum(w) / len(w))

        H = self.hist_len
        self._push(self.h_se, self.se, H)
        self._push(self.h_sf, self.sf, H)
        self._push(self.h_m, self.m, H)
        self._push(self.h_d, d, H)

        target = 0
        sig = 0.0
        if len(self.h_se) >= 40:
            se = np.asarray(self.h_se)
            sf = np.asarray(self.h_sf)
            mm = np.asarray(self.h_m)
            dd = np.asarray(self.h_d)
            sz = se / (se.std() + 1e-12)
            fz = sf / (sf.std() + 1e-12)
            mz = (mm - mm.mean()) / (mm.std() + 1e-12)
            dz = (dd - dd.mean()) / (dd.std() + 1e-12)
            # follow unexplained repricing, fade flow-driven impact
            u = sz - fz
            X = np.column_stack([mz, dz, np.ones_like(mz)])
            try:
                beta = np.linalg.lstsq(X, u, rcond=None)[0]
                resid = u - X.dot(beta)
            except Exception:
                resid = u - u.mean()
            sd = float(resid.std())
            if sd > 1e-12 and math.isfinite(sd):
                sig = float(resid[-1]) / sd
            if not math.isfinite(sig):
                sig = 0.0
            sig = max(-3.0, min(3.0, sig))
            target = int(round(35.0 * sig))
            target = max(-self.max_pos, min(self.max_pos, target))
        self.last_sig = sig

        # price band (approximate exchange reference)
        ref_w = self.mids[-300:]
        ref = sum(ref_w) / len(ref_w)
        lo = ref * 0.95 + self.tick
        hi = ref * 1.05 - self.tick

        orders = []
        diff = target - pos
        mkt_buy = 0
        mkt_sell = 0

        # aggressive leg: catch up to target or break idleness
        if diff != 0 and (abs(diff) >= 12 or self.idle >= 2):
            q = min(self.max_q, abs(diff))
            if diff > 0:
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
                mkt_buy = q
            else:
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                mkt_sell = q
        elif self.idle >= 2:
            direction = 1 if sig > 0 else (-1 if sig < 0 else self.alt)
            self.alt = -self.alt
            q = 2
            if direction > 0 and pos + q > self.max_pos:
                direction = -1
            if direction < 0 and pos - q < -self.max_pos:
                direction = 1
            if direction > 0:
                orders.append({"side": "buy", "type": "market", "qty": q})
                mkt_buy = q
            else:
                orders.append({"side": "sell", "type": "market", "qty": q})
                mkt_sell = q

        # passive leg: step in front of deep walls
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []
        try:
            bb = float(obs.get("best_bid", float("nan")))
            ba = float(obs.get("best_ask", float("nan")))
        except Exception:
            bb, ba = float("nan"), float("nan")

        if math.isfinite(bb) and math.isfinite(ba) and ba > bb and bids and asks:
            proj = pos + mkt_buy - mkt_sell
            rem = target - proj

            buy_q = 2 + max(0, rem)
            sell_q = 2 + max(0, -rem)
            buy_q = int(min(self.max_q, buy_q, max(0, self.max_pos - proj)))
            sell_q = int(min(self.max_q, sell_q, max(0, self.max_pos + proj)))

            bp = self._wall_front(bids, True, bb, ba)
            sp = self._wall_front(asks, False, bb, ba)

            if bp is not None and buy_q > 0 and len(orders) < self.max_orders:
                bp = min(max(bp, lo), hi, ba - self.tick)
                bp = self._rt(bp)
                if bp > 0 and bp < ba:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": float(bp), "qty": buy_q})
            if sp is not None and sell_q > 0 and len(orders) < self.max_orders:
                sp = max(min(sp, hi), lo, bb + self.tick)
                sp = self._rt(sp)
                if sp > bb:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": float(sp), "qty": sell_q})

        return orders[: self.max_orders]
