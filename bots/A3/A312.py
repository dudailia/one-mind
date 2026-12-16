import math
import numpy as np


class Strategy:
    """
    Self-calibrating absorption market maker.

    Core ideas:
      1. Impact residual ("absorption"): learn online how much the mid normally
         moves per unit of signed aggressive flow. When flow pushes hard but the
         price barely moves, hidden liquidity is absorbing it. When the price moves
         on little flow, the book is thin. The residual is used as a feature.
      2. Queue depletion velocity: how fast the resting size at the touch is being
         eaten or refilled while the touch price stays the same.
      3. A small forgetting-factor ridge regression maps these features (plus
         depth imbalance, flow pressure and stretch from a slow EMA) to the
         future mid move. The prediction is scaled by its own out-of-sample skill,
         so it switches itself off when it stops working.
      4. The quote width adapts to the realized markout of our own fills.
         Toxic fills widen the quotes and benign fills tighten them.
      5. Quotes are layered and skewed nonlinearly against inventory. The
         strategy crosses the spread only when the predicted edge clears the
         spread with confidence, or when inventory nears the limit.
    """

    def __init__(self, params: dict):
        p = params or {}
        self.tick = float(p.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(p.get("max_position", 100))
        self.max_q = int(p.get("max_order_qty", 10))
        self.max_orders = int(p.get("max_orders_per_tick", 10))
        self.nd = max(0, int(math.ceil(-math.log10(self.tick) - 1e-9)))

        self.H = 6
        self.nf = 6
        self.A = np.zeros((self.nf, self.nf))
        self.b = np.zeros(self.nf)
        self.w = np.zeros(self.nf)
        self.forget = 0.996
        self.ridge = 8.0
        self.n_upd = 0
        self.eye = np.eye(self.nf)

        self.sig2 = self.tick * self.tick
        self.absflow = 1.0
        self.cov_fm = 0.0
        self.var_f = 1.0
        self.mids = []
        self.flows = []
        self.ema_mid = None
        self.avgq = None
        self.qd_ema = 0.0

        self.prev_mid = None
        self.prev_pos = None
        self.prev_cash = None
        self.prev_bb = None
        self.prev_ba = None
        self.prev_qb = None
        self.prev_qa = None
        self.ptp = []
        self.ptv = []

        self.pending = []
        self.err_e = 1.0
        self.var_e = 1.0

        self.fills = []
        self.mk_e = 0.0
        self.smult = 1.0

    # ------------------------------------------------------------------ utils
    @staticmethod
    def _finite(x):
        try:
            return x is not None and math.isfinite(float(x))
        except Exception:
            return False

    @staticmethod
    def _clip(x, lo, hi):
        return lo if x < lo else (hi if x > hi else x)

    def _px(self, t):
        return round(t * self.tick, self.nd)

    def _new_flow(self, tp, tv):
        """Signed volume of trades that appeared since the last call."""
        pp, pv = self.ptp, self.ptv
        m = len(pp)
        n = len(tp)
        new_v = tv
        if m > 0:
            for k in range(m + 1):
                L = m - k
                if L > n:
                    continue
                if pp[k:] == tp[:L] and pv[k:] == tv[:L]:
                    new_v = tv[L:]
                    break
        s = 0.0
        for v in new_v:
            s += float(v)
        return s

    # ------------------------------------------------------------------- main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        tick = self.tick
        H = self.H
        step = int(obs.get("step", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))

        tp_raw = list(obs.get("trade_prices") or [])
        tv_raw = list(obs.get("trade_volumes") or [])
        n = min(len(tp_raw), len(tv_raw))
        tp = tp_raw[len(tp_raw) - n:] if n else []
        tv = tv_raw[len(tv_raw) - n:] if n else []
        new_flow = self._new_flow(tp, tv)
        self.ptp, self.ptv = tp, tv

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._finite(bb) and bids:
            bb = bids[0][0]
        if not self._finite(ba) and asks:
            ba = asks[0][0]
        if not (self._finite(bb) and self._finite(ba)):
            self.prev_pos, self.prev_cash = pos, cash
            return []
        bb = float(bb)
        ba = float(ba)
        if not (ba > bb > 0):
            self.prev_pos, self.prev_cash = pos, cash
            return []
        mid = obs.get("mid")
        mid = float(mid) if self._finite(mid) and bb <= float(mid) <= ba else 0.5 * (bb + ba)
        spread = ba - bb

        qb = float(bids[0][1]) if bids else 0.0
        qa = float(asks[0][1]) if asks else 0.0

        # --------------------------------------------------- volatility/impact
        dm = 0.0 if self.prev_mid is None else mid - self.prev_mid
        self.sig2 = 0.98 * self.sig2 + 0.02 * dm * dm
        sigma1 = max(math.sqrt(self.sig2), 0.25 * tick)
        sigH = sigma1 * math.sqrt(H)

        self.absflow = 0.97 * self.absflow + 0.03 * abs(new_flow)
        self.cov_fm = 0.98 * self.cov_fm + 0.02 * dm * new_flow
        self.var_f = 0.98 * self.var_f + 0.02 * new_flow * new_flow
        lam = self.cov_fm / (self.var_f + 1e-12)

        self.mids.append(mid)
        self.flows.append(new_flow)
        if len(self.mids) > 64:
            self.mids = self.mids[-64:]
            self.flows = self.flows[-64:]

        # ------------------------------------------------------------ features
        # depth-decayed imbalance
        B = 0.0
        Aq = 0.0
        for i, lv in enumerate(bids[:5]):
            B += math.exp(-0.6 * i) * float(lv[1])
        for i, lv in enumerate(asks[:5]):
            Aq += math.exp(-0.6 * i) * float(lv[1])
        imb = (B - Aq) / (B + Aq) if (B + Aq) > 0 else 0.0

        # flow pressure
        F5 = sum(self.flows[-5:])
        fz = self._clip(F5 / (5.0 * max(self.absflow, 1e-6)), -4.0, 4.0)

        # impact residual (absorption)
        if len(self.mids) >= 6:
            dM5 = mid - self.mids[-6]
            absorb = (lam * F5 - dM5) / (sigma1 * math.sqrt(5.0))
        else:
            absorb = 0.0
        absorb = self._clip(absorb, -4.0, 4.0)

        # queue depletion velocity
        avg_top = 0.5 * (qb + qa)
        self.avgq = avg_top if self.avgq is None else 0.97 * self.avgq + 0.03 * avg_top
        if self.prev_bb is not None:
            if abs(bb - self.prev_bb) < 0.5 * tick:
                dqb = qb - self.prev_qb
            elif bb > self.prev_bb:
                dqb = qb
            else:
                dqb = -self.prev_qb
            if abs(ba - self.prev_ba) < 0.5 * tick:
                dqa = qa - self.prev_qa
            elif ba < self.prev_ba:
                dqa = qa
            else:
                dqa = -self.prev_qa
            qdn = self._clip((dqb - dqa) / (max(self.avgq, 1e-6)), -4.0, 4.0)
            self.qd_ema = 0.6 * self.qd_ema + 0.4 * qdn
        qd = self.qd_ema

        # stretch from slow anchor
        if self.ema_mid is None:
            self.ema_mid = mid
        dev = self._clip((mid - self.ema_mid) / (sigma1 * math.sqrt(12.0)), -4.0, 4.0)
        self.ema_mid += (2.0 / 21.0) * (mid - self.ema_mid)

        x = np.array([1.0, imb, fz, absorb, qd, dev])

        # ------------------------------------------------ online learning step
        updated = False
        while self.pending and self.pending[0][0] <= step - H:
            s0, x0, m0, sh0, pn0 = self.pending.pop(0)
            yn = self._clip((mid - m0) / max(sh0, 1e-9), -6.0, 6.0)
            self.err_e = 0.99 * self.err_e + 0.01 * (yn - pn0) ** 2
            self.var_e = 0.99 * self.var_e + 0.01 * yn * yn
            self.A = self.forget * self.A + np.outer(x0, x0)
            self.b = self.forget * self.b + x0 * yn
            self.n_upd += 1
            updated = True
        if updated:
            try:
                w = np.linalg.solve(self.A + self.ridge * self.eye, self.b)
                if np.all(np.isfinite(w)):
                    self.w = w
            except Exception:
                pass

        pn = float(self._clip(float(np.dot(self.w, x)), -3.0, 3.0))
        self.pending.append((step, x, mid, sigH, pn))
        if len(self.pending) > 4 * H:
            self.pending = self.pending[-4 * H:]

        skill = 1.0 - self.err_e / max(self.var_e, 1e-9)
        conf = self._clip((skill - 0.003) * 10.0, 0.0, 1.0) * min(1.0, self.n_upd / 250.0)
        alpha = pn * sigH * conf

        # ------------------------------------------- fill markout -> width
        if self.prev_pos is not None and pos != self.prev_pos:
            dpos = pos - self.prev_pos
            dcash = cash - self.prev_cash
            px = -dcash / dpos
            if px > 0 and abs(px - mid) < 0.02 * mid + 10 * tick:
                self.fills.append((step, dpos, px))
        while self.fills and self.fills[0][0] <= step - H:
            s0, d0, p0 = self.fills.pop(0)
            mk = (mid - p0) * (1.0 if d0 > 0 else -1.0)
            self.mk_e = 0.95 * self.mk_e + 0.05 * mk
        if len(self.fills) > 50:
            self.fills = self.fills[-50:]
        tox = -self.mk_e / sigma1
        target = self._clip(1.0 + 0.5 * tox, 0.75, 2.2)
        self.smult = 0.9 * self.smult + 0.1 * target

        # ------------------------------------------------------------- quoting
        if qb + qa > 0:
            micro_top = (ba * qb + bb * qa) / (qb + qa)
        else:
            micro_top = mid
        fv = mid + 0.5 * (micro_top - mid) + alpha

        inv = pos / float(self.max_pos)
        hb = max(0.5 * tick, 0.45 * spread, 0.7 * sigma1) * self.smult * (1.0 + 0.12 * min(abs(fz), 3.0))
        skew = (0.5 * inv + 0.7 * inv * abs(inv)) * (hb + 2.0 * sigma1)
        r = fv - skew

        orders = []
        buy_cap = self.max_pos - pos
        sell_cap = self.max_pos + pos
        bb_t = int(round(bb / tick))
        ba_t = int(round(ba / tick))

        # Aggressive actions
        margin = 0.3 * sigma1 + 0.5 * tick
        took = False
        if conf > 0.25 and r - ba > margin and buy_cap > 0:
            q = min(self.max_q, buy_cap, max(1, int((r - ba) / sigma1 * 4)))
            orders.append({"side": "buy", "type": "market", "qty": int(q)})
            buy_cap -= q
            took = True
        elif conf > 0.25 and bb - r > margin and sell_cap > 0:
            q = min(self.max_q, sell_cap, max(1, int((bb - r) / sigma1 * 4)))
            orders.append({"side": "sell", "type": "market", "qty": int(q)})
            sell_cap -= q
            took = True
        if not took:
            if inv > 0.9 and alpha <= 0 and sell_cap > 0:
                q = min(5, sell_cap, pos)
                if q > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                    sell_cap -= q
            elif inv < -0.9 and alpha >= 0 and buy_cap > 0:
                q = min(5, buy_cap, -pos)
                if q > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
                    buy_cap -= q

        # Passive layered quotes
        bid_t = int(math.floor((r - hb) / tick + 0.5 - 1e-9))
        ask_t = int(math.ceil((r + hb) / tick - 0.5 + 1e-9))
        bid_t = min(bid_t, ba_t - 1)
        ask_t = max(ask_t, bb_t + 1)
        if bid_t >= ask_t:
            if inv > 0:
                bid_t = ask_t - 1
            else:
                ask_t = bid_t + 1
            bid_t = min(bid_t, ba_t - 1)
            ask_t = max(ask_t, bb_t + 1)

        gap_t = max(1, int(round((0.5 * sigma1 + 0.25 * spread) / tick)))
        layer_w = (1.0, 0.75, 0.55)
        buy_base = self.max_q * 0.55 * (1.0 - inv)
        sell_base = self.max_q * 0.55 * (1.0 + inv)

        for k, wk in enumerate(layer_w):
            if len(orders) >= self.max_orders:
                break
            q = int(round(buy_base * wk))
            q = min(q, self.max_q, buy_cap)
            pt = bid_t - k * gap_t
            if q >= 1 and pt > 0:
                orders.append({"side": "buy", "type": "limit", "price": self._px(pt), "qty": int(q)})
                buy_cap -= q
            if len(orders) >= self.max_orders:
                break
            q = int(round(sell_base * wk))
            q = min(q, self.max_q, sell_cap)
            pt = ask_t + k * gap_t
            if q >= 1 and pt > 0:
                orders.append({"side": "sell", "type": "limit", "price": self._px(pt), "qty": int(q)})
                sell_cap -= q

        # ---------------------------------------------------------- bookkeeping
        self.prev_mid = mid
        self.prev_pos = pos
        self.prev_cash = cash
        self.prev_bb, self.prev_ba = bb, ba
        self.prev_qb, self.prev_qa = qb, qa

        return orders[: self.max_orders]
