# Strategy: Own-fill toxicity learner that measures the 8-step markout of its own small passive fills to learn whether counterparties are informed or noise, turns recent fill flow into a toxicity-signed signal, strips out (via rolling exponentially weighted ridge regression) everything explained by the 3-step and 10-step mid moves and the trade-VWAP stretch, and steps toward a target driven only by that orthogonal residual, mostly with market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.H = 8
        self.prev_pos = 0
        self.prev_mid = None
        self.mids = []
        self.var = (2 * self.tick) ** 2
        self.last_mkt = 0
        self.last_bid_px = None
        self.last_ask_px = None
        self.pending = []
        self.tau = 0.0
        self.tau_n = 0.0
        self.flow = 0.0
        self.idle = 0

        self.k = 4
        self.A = np.eye(self.k) * 1.0
        self.b = np.zeros(self.k)
        self.lam = 0.99
        self.ridge = 2.0
        self.res_var = 1.0
        self.sig_var = 1.0

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        pos = int(obs.get("position", 0) or 0)
        if not math.isfinite(mid) or mid <= 0:
            self.prev_pos = pos
            self.last_mkt = 0
            self.last_bid_px = None
            self.last_ask_px = None
            return []
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        try:
            best_bid = float(obs.get("best_bid")) if bids else mid - self.tick
            best_ask = float(obs.get("best_ask")) if asks else mid + self.tick
        except Exception:
            best_bid, best_ask = mid - self.tick, mid + self.tick
        if not (math.isfinite(best_bid) and math.isfinite(best_ask)) or best_ask <= best_bid:
            best_bid = mid - self.tick
            best_ask = mid + self.tick

        # volatility
        if self.prev_mid is not None:
            d = mid - self.prev_mid
            self.var = 0.97 * self.var + 0.03 * d * d
        self.prev_mid = mid
        vol = max(math.sqrt(self.var), self.tick)
        self.mids.append(mid)
        if len(self.mids) > 20:
            self.mids = self.mids[-20:]

        # passive fill attribution
        dpos = pos - self.prev_pos
        passive = dpos - self.last_mkt
        if dpos != 0:
            self.idle = 0
        else:
            self.idle += 1
        if passive > 0 and self.last_bid_px is not None:
            self.pending.append((step, passive, self.last_bid_px))
        elif passive < 0 and self.last_ask_px is not None:
            self.pending.append((step, passive, self.last_ask_px))
        self.flow = 0.9 * self.flow + float(passive)

        # markouts
        keep = []
        denom = vol * math.sqrt(self.H)
        for (s, q, px) in self.pending:
            if step - s >= self.H:
                m = math.copysign(1.0, q) * (mid - px) / denom
                m = max(-3.0, min(3.0, m))
                w = min(abs(q) / 3.0, 1.0) * 0.06
                self.tau = (1 - w) * self.tau + w * m
                self.tau_n = min(self.tau_n + w, 1.0)
            else:
                keep.append((s, q, px))
        self.pending = keep[-200:]

        tau = max(-1.0, min(1.0, self.tau)) * self.tau_n
        raw = tau * self.flow
        self.sig_var = 0.98 * self.sig_var + 0.02 * raw * raw
        s = raw / max(math.sqrt(self.sig_var), 1e-6)

        # features to strip out (short-horizon reversal information)
        n = len(self.mids)
        r3 = (mid - self.mids[-4]) / (vol * math.sqrt(3)) if n >= 4 else 0.0
        r10 = (mid - self.mids[-11]) / (vol * math.sqrt(10)) if n >= 11 else 0.0
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        st = 0.0
        try:
            m_ = min(len(tp), len(tv))
            if m_ > 0:
                p = np.asarray(tp[-m_:], dtype=float)
                v = np.abs(np.asarray(tv[-m_:], dtype=float))
                sv = float(v.sum())
                if sv > 0:
                    vwap = float((p * v).sum() / sv)
                    st = (mid - vwap) / (vol * 3.0)
        except Exception:
            st = 0.0
        r3 = max(-4.0, min(4.0, r3))
        r10 = max(-4.0, min(4.0, r10))
        st = max(-4.0, min(4.0, st))
        x = np.array([1.0, r3, r10, st])

        try:
            beta = np.linalg.solve(self.A + self.ridge * np.eye(self.k), self.b)
        except Exception:
            beta = np.zeros(self.k)
        e = s - float(x @ beta)
        self.A = self.lam * self.A + np.outer(x, x)
        self.b = self.lam * self.b + x * s
        self.res_var = 0.98 * self.res_var + 0.02 * e * e
        z = e / max(math.sqrt(self.res_var), 1e-6)

        target = 45.0 * math.tanh(0.8 * z) * (0.3 + 0.7 * self.tau_n)
        target = int(round(max(-70.0, min(70.0, target))))
        gap = target - pos

        orders = []
        mkt = 0
        if abs(gap) >= 4:
            mkt = int(math.copysign(min(self.max_qty, max(2, abs(gap) // 2)), gap))
        elif self.idle >= 2:
            if gap != 0:
                mkt = int(math.copysign(min(3, abs(gap)), gap))
            else:
                mkt = 1 if (z > 0 or (z == 0 and pos < 0)) else -1
        if mkt > 0:
            mkt = min(mkt, max(0, self.max_pos - pos))
        elif mkt < 0:
            mkt = max(mkt, -max(0, self.max_pos + pos))
        if mkt > 0:
            orders.append({"side": "buy", "type": "market", "qty": int(mkt)})
        elif mkt < 0:
            orders.append({"side": "sell", "type": "market", "qty": int(-mkt)})

        # small passive quotes: mainly for markout learning, larger only on gap side
        post = pos + mkt
        g2 = target - post
        bq = 1 + (min(4, g2) if g2 > 0 else 0)
        aq = 1 + (min(4, -g2) if g2 < 0 else 0)
        bq = int(min(bq, max(0, self.max_pos - post), self.max_qty))
        aq = int(min(aq, max(0, self.max_pos + post), self.max_qty))
        bid_px = round(best_bid, 2)
        ask_px = round(best_ask, 2)
        if ask_px <= bid_px:
            ask_px = round(bid_px + self.tick, 2)

        self.last_bid_px = None
        self.last_ask_px = None
        if bq > 0 and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": bq})
            self.last_bid_px = bid_px
        if aq > 0 and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": aq})
            self.last_ask_px = ask_px

        self.last_mkt = mkt
        self.prev_pos = pos
        return orders
