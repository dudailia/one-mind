import math
import numpy as np


class Strategy:
    """
    Impact-Residual Adaptive Market Maker.

    Idea: every trade burst should move the price by roughly kappa * signed
    flow, where kappa is a price-impact coefficient learned online. The part
    of the move that flow does not explain (the impact residual) reveals
    hidden liquidity: icebergs absorbing flow, or a book thinned out by
    vanishing quotes.

    The residual is combined with book-shape, micro-price, flow and drift
    features. A recursive-least-squares model with forgetting maps these
    features to the volatility-normalised mid move over the next few steps.
    The model's out-of-sample skill is tracked continuously, and the learned
    alpha is trusted only in proportion to that skill.

    The alpha shifts a reservation price around which we quote passively.
    Quotes are skewed by inventory and widened on the side currently facing
    toxic one-way flow. We take liquidity only when the predicted move
    clearly exceeds the cost of crossing the spread.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxpos = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxn = int(params.get("max_orders_per_tick", 10))
        try:
            self.dec = max(0, int(round(-math.log10(self.tick)))) + 1
        except Exception:
            self.dec = 3

        self.H = 5
        self.d = 7
        self.w = np.zeros(self.d)
        self.P = np.eye(self.d) * 5.0
        self.lam = 0.997
        self.buf = []
        self.t = 0
        self.nupd = 0

        self.vol = None
        self.var = None
        self.prev_mid = None
        self.ema_fast = None
        self.ema_slow = None

        self.cFF = 1e-9
        self.cFP = 0.0
        self.trade_sig = None

        self.spp = 1e-9
        self.syy = 1e-9
        self.spy = 0.0

        self.last_take = -1000

    # ---------- helpers ----------
    def _floor_px(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, self.dec)

    def _ceil_px(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, self.dec)

    @staticmethod
    def _clip(v, lo, hi):
        return lo if v < lo else (hi if v > hi else v)

    @staticmethod
    def _ok(v):
        return v is not None and isinstance(v, (int, float)) and math.isfinite(v)

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        self.t += 1
        tick = self.tick
        mid = obs.get("mid")
        if not self._ok(mid) or mid <= 0:
            return []
        mid = float(mid)

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        have_bid = self._ok(bb) and bb > 0
        have_ask = self._ok(ba) and ba > 0
        if not have_bid:
            bb = mid - tick
        if not have_ask:
            ba = mid + tick
        bb = float(bb)
        ba = float(ba)
        if ba <= bb:
            ba = bb + tick
        spread = max(ba - bb, tick)

        # ---- volatility & EMAs ----
        if self.prev_mid is None:
            self.var = max(spread * 0.5, tick) ** 2
            self.ema_fast = mid
            self.ema_slow = mid
        else:
            dm = mid - self.prev_mid
            self.var = 0.95 * self.var + 0.05 * dm * dm
            self.ema_fast += 0.15 * (mid - self.ema_fast)
            self.ema_slow += 0.02 * (mid - self.ema_slow)
        self.prev_mid = mid
        vol = max(math.sqrt(self.var), 0.5 * tick)
        self.vol = vol

        # ---- book features ----
        wts = (1.0, 0.6, 0.36, 0.22, 0.13)
        bq = 0.0
        aq = 0.0
        for i, lvl in enumerate(bids[:5]):
            try:
                bq += wts[i] * float(lvl[1])
            except Exception:
                pass
        for i, lvl in enumerate(asks[:5]):
            try:
                aq += wts[i] * float(lvl[1])
            except Exception:
                pass
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        try:
            b1q = float(bids[0][1]) if bids else 0.0
            a1q = float(asks[0][1]) if asks else 0.0
        except Exception:
            b1q, a1q = 0.0, 0.0
        if b1q + a1q > 0:
            micro = (bb * a1q + ba * b1q) / (b1q + a1q)
            fmicro = self._clip((micro - mid) / spread, -1.0, 1.0)
        else:
            fmicro = 0.0

        # ---- trade-flow features ----
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        n = min(len(tp), len(tv))
        flow = 0.0
        flow20 = 0.0
        resid = 0.0
        if n >= 11:
            tpl = [float(p) for p in tp[n - 11 - (len(tp) - n) if False else len(tp) - 11:]]
            tvl = [float(v) for v in tv[len(tv) - 10:]]
            F = sum(tvl)
            A = sum(abs(v) for v in tvl)
            flow = F / A if A > 0 else 0.0
            dP = tpl[-1] - tpl[0]
            sig = (n, tpl[-1], tvl[-1], sum(tvl[-5:]))
            if sig != self.trade_sig:
                self.trade_sig = sig
                self.cFF = 0.98 * self.cFF + 0.02 * F * F
                self.cFP = 0.98 * self.cFP + 0.02 * F * dP
            kappa = self.cFP / self.cFF if self.cFF > 1e-12 else 0.0
            resid = self._clip((dP - kappa * F) / vol, -5.0, 5.0)
            m = min(20, n)
            tv20 = [float(v) for v in tv[len(tv) - m:]]
            A20 = sum(abs(v) for v in tv20)
            flow20 = sum(tv20) / A20 if A20 > 0 else 0.0
        elif n >= 2:
            tvl = [float(v) for v in tv[len(tv) - n:]]
            A = sum(abs(v) for v in tvl)
            flow = sum(tvl) / A if A > 0 else 0.0
            flow20 = flow

        f_dev = self._clip((mid - self.ema_slow) / vol, -5.0, 5.0)
        f_trend = self._clip((self.ema_fast - self.ema_slow) / vol, -5.0, 5.0)

        x = np.array([1.0, imb, fmicro, flow, resid, f_dev, f_trend])

        # ---- learn from matured samples (RLS) ----
        while self.buf and self.buf[0][0] <= self.t - self.H:
            _, x0, m0, v0, p0 = self.buf.pop(0)
            y = self._clip((mid - m0) / v0, -6.0, 6.0)
            self.spp = 0.995 * self.spp + 0.005 * p0 * p0
            self.syy = 0.995 * self.syy + 0.005 * y * y
            self.spy = 0.995 * self.spy + 0.005 * p0 * y
            Px = self.P @ x0
            denom = self.lam + float(x0 @ Px)
            if denom > 1e-12:
                k = Px / denom
                err = y - float(self.w @ x0)
                self.w = self.w + k * err
                self.P = (self.P - np.outer(k, Px)) / self.lam
                tr = float(np.trace(self.P))
                if not math.isfinite(tr) or tr > 1e4:
                    self.P = np.eye(self.d) * 5.0
                self.nupd += 1
            if not np.all(np.isfinite(self.w)):
                self.w = np.zeros(self.d)
                self.P = np.eye(self.d) * 5.0

        pred = self._clip(float(self.w @ x), -3.0, 3.0)
        self.buf.append((self.t, x, mid, vol, pred))
        if len(self.buf) > 4 * self.H:
            self.buf = self.buf[-4 * self.H:]

        corr = self.spy / math.sqrt(self.spp * self.syy) if self.spp > 1e-12 and self.syy > 1e-12 else 0.0
        conf = self._clip((corr - 0.02) * 4.0, 0.0, 1.0) if self.nupd > 150 else 0.0
        alpha = self._clip(pred * vol * conf, -3.0 * spread, 3.0 * spread)

        # ---- inventory & order construction ----
        pos = int(obs.get("position", 0) or 0)
        q = pos / float(self.maxpos) if self.maxpos > 0 else 0.0
        cap_buy = max(0, self.maxpos - pos)
        cap_sell = max(0, self.maxpos + pos)
        orders = []

        # Aggressive alpha taking
        if conf > 0 and self.t - self.last_take >= self.H:
            edge = abs(alpha) - (0.5 * spread + tick)
            if edge > 0:
                if alpha > 0 and have_ask and pos < 0.5 * self.maxpos and cap_buy > 0:
                    qty = int(min(4, self.maxq, cap_buy))
                    if qty > 0:
                        orders.append({"side": "buy", "type": "market", "qty": qty})
                        cap_buy -= qty
                        self.last_take = self.t
                elif alpha < 0 and have_bid and pos > -0.5 * self.maxpos and cap_sell > 0:
                    qty = int(min(4, self.maxq, cap_sell))
                    if qty > 0:
                        orders.append({"side": "sell", "type": "market", "qty": qty})
                        cap_sell -= qty
                        self.last_take = self.t

        # Emergency inventory relief when alpha does not support the position
        if abs(q) > 0.9 and alpha * pos <= 0 and not orders:
            qty = int(min(3, self.maxq))
            if pos > 0 and have_bid:
                orders.append({"side": "sell", "type": "market", "qty": qty})
                cap_sell -= qty
            elif pos < 0 and have_ask:
                orders.append({"side": "buy", "type": "market", "qty": qty})
                cap_buy -= qty

        # Passive quoting around a skewed reservation price
        inv_skew = q * (0.5 * spread + 1.5 * vol)
        res = mid + alpha - inv_skew
        half = max(0.5 * spread, tick)

        bid_px = res - half - max(0.0, -flow20) * 0.5 * vol
        ask_px = res + half + max(0.0, flow20) * 0.5 * vol

        wide = spread >= 3 * tick - 1e-9
        bid_cap = bb + tick if wide else bb
        ask_cap = ba - tick if wide else ba
        bid_px = min(bid_px, bid_cap, ba - tick)
        ask_px = max(ask_px, ask_cap, bb + tick)
        bid_px = self._floor_px(bid_px)
        ask_px = self._ceil_px(ask_px)

        layer_gap = max(2 * tick, vol)
        base = 0.6 * self.maxq

        bsz = int(round(base * self._clip(1.0 - q, 0.0, 2.0)))
        ssz = int(round(base * self._clip(1.0 + q, 0.0, 2.0)))

        if bid_px > 0:
            s1 = int(min(bsz, self.maxq, cap_buy))
            if s1 > 0 and len(orders) < self.maxn:
                orders.append({"side": "buy", "type": "limit", "price": float(bid_px), "qty": s1})
                cap_buy -= s1
            s2 = int(min(round(0.4 * self.maxq * self._clip(1.0 - q, 0.0, 2.0)), self.maxq, cap_buy))
            p2 = self._floor_px(bid_px - layer_gap)
            if s2 > 0 and p2 > 0 and len(orders) < self.maxn:
                orders.append({"side": "buy", "type": "limit", "price": float(p2), "qty": s2})
                cap_buy -= s2

        if ask_px > 0:
            s1 = int(min(ssz, self.maxq, cap_sell))
            if s1 > 0 and len(orders) < self.maxn:
                orders.append({"side": "sell", "type": "limit", "price": float(ask_px), "qty": s1})
                cap_sell -= s1
            s2 = int(min(round(0.4 * self.maxq * self._clip(1.0 + q, 0.0, 2.0)), self.maxq, cap_sell))
            p2 = self._ceil_px(ask_px + layer_gap)
            if s2 > 0 and len(orders) < self.maxn:
                orders.append({"side": "sell", "type": "limit", "price": float(p2), "qty": s2})
                cap_sell -= s2

        return orders[: self.maxn]
