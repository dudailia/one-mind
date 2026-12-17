# Strategy: Variance-ratio regime trader that measures, online, whether 20-step mid returns are trending (variance ratio above 1) or reverting (below 1), takes a slowly smoothed position with or against the latest 20-step move accordingly, and strips out any part of that signal explained by short-horizon quote order-flow imbalance, top-of-book imbalance, recent trade flow and a long-EWMA deviation, executing in small sliced market orders and touch quotes.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.H = 20
        self.a_var = 0.01
        self.mids = []
        self.var1 = 1e-8
        self.varH = 1e-8
        self.n_ret = 0
        # long EWMA anchor
        self.ewma = None
        self.ewvar = 1e-8
        # OFI state
        self.prev_bb = None
        self.prev_ba = None
        self.prev_bq = None
        self.prev_aq = None
        self.ofi_hist = []
        self.ofi_abs = 1.0
        self.flow_abs = 1.0
        # online residualization
        self.k = 4
        self.a_reg = 0.01
        self.XX = np.eye(self.k) * 1e-3
        self.Xy = np.zeros(self.k)
        self.res_var = 1e-4
        self.n_reg = 0
        # target / execution
        self.smooth_target = 0.0
        self.noise = 0.0
        self.last_pos = None
        self.idle = 0
        self.last_mid = None

    def _clip_qty(self, q):
        return int(max(0, min(self.max_qty, q)))

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _ofi(self, bb, ba, bq, aq):
        if self.prev_bb is None:
            e = 0.0
        else:
            e = 0.0
            if bb >= self.prev_bb:
                e += bq
            if bb <= self.prev_bb:
                e -= self.prev_bq
            if ba <= self.prev_ba:
                e -= aq
            if ba >= self.prev_ba:
                e += self.prev_aq
        self.prev_bb, self.prev_ba, self.prev_bq, self.prev_aq = bb, ba, bq, aq
        return e

    def _on_tick(self, obs):
        pos = int(obs.get("position", 0))
        mid = obs.get("mid", None)
        bb = obs.get("best_bid", None)
        ba = obs.get("best_ask", None)
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []
        if mid is None or not np.isfinite(mid) or mid <= 0:
            mid = self.last_mid
        if mid is None:
            return []
        self.last_mid = mid

        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        have_book = (bb is not None and ba is not None and bb > 0 and ba > 0
                     and ba > bb and len(bids) > 0 and len(asks) > 0)

        # ---- control features (information used by other traders) ----
        ofi_z = 0.0
        tob = 0.0
        if have_book:
            bq = float(bids[0][1])
            aq = float(asks[0][1])
            e = self._ofi(bb, ba, bq, aq)
            self.ofi_hist.append(e)
            if len(self.ofi_hist) > 5:
                self.ofi_hist = self.ofi_hist[-5:]
            s = sum(self.ofi_hist)
            self.ofi_abs = 0.97 * self.ofi_abs + 0.03 * abs(s)
            ofi_z = max(-3.0, min(3.0, s / max(self.ofi_abs, 1e-6)))
            tob = (bq - aq) / max(bq + aq, 1e-9)

        tv = obs.get("trade_volumes", []) or []
        f = float(sum(tv[-10:])) if len(tv) > 0 else 0.0
        self.flow_abs = 0.97 * self.flow_abs + 0.03 * abs(f)
        flow_z = max(-3.0, min(3.0, f / max(self.flow_abs, 1e-6)))

        if self.ewma is None:
            self.ewma = mid
        dev = mid - self.ewma
        self.ewvar = 0.99 * self.ewvar + 0.01 * dev * dev
        self.ewma = 0.99 * self.ewma + 0.01 * mid
        mr_z = max(-3.0, min(3.0, dev / math.sqrt(max(self.ewvar, 1e-12))))

        # ---- variance-ratio regime signal ----
        self.mids.append(mid)
        if len(self.mids) > self.H + 5:
            self.mids = self.mids[-(self.H + 5):]
        H = self.H
        raw = 0.0
        if len(self.mids) >= 2:
            r1 = math.log(self.mids[-1] / self.mids[-2])
            self.var1 = (1 - self.a_var) * self.var1 + self.a_var * r1 * r1
        if len(self.mids) > H:
            rH = math.log(self.mids[-1] / self.mids[-1 - H])
            self.varH = (1 - self.a_var) * self.varH + self.a_var * rH * rH
            self.n_ret += 1
            vr = self.varH / max(H * self.var1, 1e-14)
            regime = math.tanh(3.0 * (vr - 1.0))
            zH = max(-3.0, min(3.0, rH / math.sqrt(max(self.varH, 1e-14))))
            raw = regime * zH

        # ---- online residualization against control features ----
        x = np.array([ofi_z, tob, flow_z, mr_z])
        resid = raw
        if self.n_ret > 0:
            self.XX = (1 - self.a_reg) * self.XX + self.a_reg * np.outer(x, x)
            self.Xy = (1 - self.a_reg) * self.Xy + self.a_reg * x * raw
            self.n_reg += 1
            if self.n_reg > 30:
                beta = np.linalg.solve(self.XX + 1e-3 * np.eye(self.k), self.Xy)
                resid = raw - float(np.dot(beta, x))
            self.res_var = 0.98 * self.res_var + 0.02 * resid * resid
        rz = resid / math.sqrt(max(self.res_var, 1e-8))
        rz = max(-3.0, min(3.0, rz))

        # independent dither so position keeps moving
        self.noise = 0.7 * self.noise + 0.3 * np.random.randn()

        if self.n_ret < 30:
            core = 0.0
        else:
            core = 0.7 * self.max_pos * math.tanh(0.8 * rz)
        self.smooth_target = 0.85 * self.smooth_target + 0.15 * core
        target = int(round(self.smooth_target + 6.0 * self.noise))
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        orders = []

        def mkt(side, q):
            q = self._clip_qty(q)
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": q})

        def lim(side, price, q):
            q = self._clip_qty(q)
            if q > 0 and price > 0:
                orders.append({"side": side, "type": "limit",
                               "price": round(round(price / self.tick) * self.tick, 2),
                               "qty": q})

        side = "buy" if diff > 0 else "sell"
        ad = abs(diff)

        if ad >= 6:
            mkt(side, min(ad, 6))
        elif ad >= 1:
            if self.idle >= 2 or not have_book:
                mkt(side, min(ad, 3))
            else:
                px = bb if side == "buy" else ba
                lim(side, px, ad)
        elif self.idle >= 2:
            s = "buy" if (pos < 0 or (pos == 0 and np.random.rand() < 0.5)) else "sell"
            mkt(s, 1)

        return orders[: self.max_orders]
