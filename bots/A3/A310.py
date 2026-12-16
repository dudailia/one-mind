import math
import numpy as np


class Strategy:
    """
    Impact-Deficit Market Maker with Markout-Adaptive Width.

    Ideas:
      1. Impact deficit: an online Kyle-lambda estimate (price change per unit
         of signed aggressive volume) predicts how far each burst of trade
         flow should move the mid. When aggressive flow under-moves the price,
         it is being absorbed by hidden or replenishing liquidity on the other
         side, and price tends to drift toward the absorber. When flow
         over-moves the price, the opposite side is thin and the move tends
         to continue. The residual (actual - expected), gated by flow
         intensity, is a directional signal.
      2. Self-toxicity meter: every fill is reconstructed from cash and
         position deltas and marked to the mid H steps later. A negative
         running markout (being picked off) widens the quotes; a positive one
         tightens them.
      3. Regime switch from a variance ratio: when the market mean-reverts,
         lean against deviations from a slow anchor; when it trends, lean with
         them.
      4. Distance-weighted depth imbalance and normalized best-level flow,
         used as small corrections to the fair value.
      5. Inventory-skewed reservation price, layered passive quotes, and
         opportunistic crossing only when the fair value clears the far touch.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.maxpos = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))

        self.prev_mid = None
        self.prev_bb = None
        self.prev_ba = None
        self.prev_bq = 0.0
        self.prev_aq = 0.0
        self.prev_trades = []
        self.first_trades = True

        self.v1 = 0.0
        self.v10 = 0.0
        self.mids = []
        self.ema_mid = None
        self.spread_ema = None

        self.ofi_scale = 1.0
        self.ofi_ema = 0.0

        self.flow_scale = 1.0
        self.sxy = 0.0
        self.sxx = 0.0
        self.abs_sig = 0.0

        self.last_pos = None
        self.last_cash = None
        self.pending = []
        self.mo_ema = 0.0
        self.H = 6

    # ---------------------------------------------------------------- helpers
    def _fin(self, x):
        try:
            x = float(x)
        except Exception:
            return False
        return math.isfinite(x)

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 8)

    def _new_trades(self, cur):
        prev = self.prev_trades
        m = len(prev)
        n = len(cur)
        if m == 0:
            return cur
        for s in range(0, m + 1):
            ov = m - s
            if ov > n:
                continue
            if prev[s:] == cur[:ov]:
                return cur[ov:]
        return cur

    # ------------------------------------------------------------------- main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        step = int(obs.get("step", 0))
        bids = list(obs.get("bids") or [])
        asks = list(obs.get("asks") or [])

        bb = float(bids[0][0]) if bids else float(obs.get("best_bid", float("nan")))
        ba = float(asks[0][0]) if asks else float(obs.get("best_ask", float("nan")))
        bq = float(bids[0][1]) if bids else 0.0
        aq = float(asks[0][1]) if asks else 0.0
        have_bb = self._fin(bb) and bb > 0
        have_ba = self._fin(ba) and ba > 0

        m = obs.get("mid", float("nan"))
        if not self._fin(m) or m <= 0:
            if have_bb and have_ba:
                m = 0.5 * (bb + ba)
            elif self.prev_mid is not None:
                m = self.prev_mid
            else:
                return []
        m = float(m)

        if have_bb and have_ba and ba > bb:
            spread = ba - bb
        else:
            spread = self.spread_ema if self.spread_ema is not None else 2 * tick
        spread = max(spread, tick)
        self.spread_ema = spread if self.spread_ema is None else 0.95 * self.spread_ema + 0.05 * spread
        if not have_bb:
            bb = m - spread / 2.0
        if not have_ba:
            ba = m + spread / 2.0

        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))

        # ---------------------------------------------- fill reconstruction
        if self.last_pos is not None:
            dpos = pos - self.last_pos
            if dpos != 0 and self._fin(cash) and self._fin(self.last_cash):
                px = -(cash - self.last_cash) / dpos
                if self._fin(px) and abs(px - m) < max(20 * tick, 5 * spread):
                    self.pending.append((step + self.H, 1 if dpos > 0 else -1, px, abs(dpos)))
        if self.pending:
            keep = []
            for item in self.pending:
                due, sgn, px, q = item
                if due <= step:
                    mo = sgn * (m - px)
                    a = min(0.25, 0.02 * q)
                    self.mo_ema = (1 - a) * self.mo_ema + a * mo
                else:
                    keep.append(item)
            self.pending = keep[-200:]

        # ---------------------------------------------- volatility / regime
        dm = (m - self.prev_mid) if self.prev_mid is not None else 0.0
        self.v1 = 0.97 * self.v1 + 0.03 * dm * dm
        self.mids.append(m)
        if len(self.mids) > 80:
            self.mids = self.mids[-80:]
        if len(self.mids) >= 11:
            d10 = m - self.mids[-11]
            self.v10 = 0.97 * self.v10 + 0.03 * d10 * d10
        vr = self.v10 / (10.0 * self.v1) if self.v1 > 1e-12 else 1.0
        sig = max(math.sqrt(max(self.v1, 0.0)), 0.5 * tick)
        self.ema_mid = m if self.ema_mid is None else 0.95 * self.ema_mid + 0.05 * m

        # ---------------------------------------------- depth imbalance
        B = 0.0
        A = 0.0
        for lv in bids[:5]:
            p, q = float(lv[0]), float(lv[1])
            d = max(0.0, (m - p) / tick)
            B += q / (1.0 + 0.5 * d)
        for lv in asks[:5]:
            p, q = float(lv[0]), float(lv[1])
            d = max(0.0, (p - m) / tick)
            A += q / (1.0 + 0.5 * d)
        imb = (B - A) / (B + A) if (B + A) > 0 else 0.0

        # ---------------------------------------------- best-level flow
        e = 0.0
        if self.prev_bb is not None and have_bb and have_ba:
            if bb > self.prev_bb + 1e-9:
                eb = bq
            elif bb < self.prev_bb - 1e-9:
                eb = -self.prev_bq
            else:
                eb = bq - self.prev_bq
            if ba < self.prev_ba - 1e-9:
                ea = aq
            elif ba > self.prev_ba + 1e-9:
                ea = -self.prev_aq
            else:
                ea = aq - self.prev_aq
            e = eb - ea
        self.ofi_scale = 0.95 * self.ofi_scale + 0.05 * abs(e) + 1e-9
        ofi_n = max(-3.0, min(3.0, e / self.ofi_scale))
        self.ofi_ema = 0.7 * self.ofi_ema + 0.3 * ofi_n

        # ---------------------------------------------- trades / impact deficit
        tp = list(obs.get("trade_prices") or [])
        tv = list(obs.get("trade_volumes") or [])
        k = min(len(tp), len(tv))
        cur = [(float(tp[i]), float(tv[i])) for i in range(k)]
        if self.first_trades:
            new = []
            self.first_trades = False
        else:
            new = self._new_trades(cur)
        self.prev_trades = cur
        nv = 0.0
        for _, v in new:
            nv += v
        self.flow_scale = 0.95 * self.flow_scale + 0.05 * abs(nv) + 1e-9
        self.sxy = 0.98 * self.sxy + nv * dm
        self.sxx = 0.98 * self.sxx + nv * nv
        lam = max(0.0, self.sxy / self.sxx) if self.sxx > 1e-9 else 0.0
        r = dm - lam * nv
        gate = abs(nv) / (abs(nv) + self.flow_scale)
        self.abs_sig = 0.85 * self.abs_sig + 0.15 * (r * gate)
        abs_term = max(-2 * sig, min(2 * sig, 1.5 * self.abs_sig))

        # ---------------------------------------------- regime term
        regime = 0.0
        if step >= 30:
            dev = m - self.ema_mid
            if vr < 0.85:
                regime = -min(0.85 - vr, 0.6) * 1.5 * dev
            elif vr > 1.15:
                regime = min(vr - 1.15, 1.0) * 0.5 * dev
            regime = max(-2 * sig, min(2 * sig, regime))

        # ---------------------------------------------- fair value
        alpha = 0.3 * imb * spread + 0.12 * self.ofi_ema * spread + abs_term + regime
        lim = spread + 2 * sig
        alpha = max(-lim, min(lim, alpha))
        fair = m + alpha

        # ---------------------------------------------- toxicity-adaptive width
        tox = self.mo_ema / (sig + tick)
        wmult = max(0.7, min(3.0, 1.0 - 1.5 * tox))
        h = max(0.45 * spread, 0.6 * sig, tick) * wmult
        if step < 20:
            h *= 1.5

        inv = pos / float(self.maxpos) if self.maxpos > 0 else 0.0
        skew = (inv + 0.5 * inv ** 3) * (0.5 * spread + 2.0 * sig + tick) * 1.2
        res = fair - skew

        bid0 = math.floor((res - h) / tick + 1e-9) * tick
        ask0 = math.ceil((res + h) / tick - 1e-9) * tick
        bid0 = min(bid0, ba - tick)
        ask0 = max(ask0, bb + tick)
        if bid0 >= ask0:
            bid0 = ask0 - tick

        orders = []
        buy_cap = max(0, self.maxpos - pos)
        sell_cap = max(0, self.maxpos + pos)

        # ---------------------------------------------- opportunistic taking
        take_th = 0.5 * tick + 0.2 * sig + max(0.0, -self.mo_ema)
        if step >= 20:
            if res - ba > take_th and buy_cap > 0 and inv < 0.6:
                q = int(min(self.maxq, buy_cap, max(1, aq if aq > 0 else self.maxq)))
                if q > 0:
                    orders.append({"side": "buy", "type": "limit", "price": self._rp(ba), "qty": q})
                    buy_cap -= q
            elif bb - res > take_th and sell_cap > 0 and inv > -0.6:
                q = int(min(self.maxq, sell_cap, max(1, bq if bq > 0 else self.maxq)))
                if q > 0:
                    orders.append({"side": "sell", "type": "limit", "price": self._rp(bb), "qty": q})
                    sell_cap -= q

        # ---------------------------------------------- inventory relief
        if inv > 0.85 and sell_cap > 0 and fair < bb + 0.5 * spread and len(orders) == 0:
            q = int(min(3, sell_cap))
            orders.append({"side": "sell", "type": "limit", "price": self._rp(bb), "qty": q})
            sell_cap -= q
        elif inv < -0.85 and buy_cap > 0 and fair > ba - 0.5 * spread and len(orders) == 0:
            q = int(min(3, buy_cap))
            orders.append({"side": "buy", "type": "limit", "price": self._rp(ba), "qty": q})
            buy_cap -= q

        # ---------------------------------------------- layered passive quotes
        lstep = max(tick, math.ceil(0.75 * sig / tick - 1e-9) * tick)
        nlev = 1 if step < 20 else 3
        bfac = max(0.2, min(1.0, 1.0 - inv))
        sfac = max(0.2, min(1.0, 1.0 + inv))
        if step < 20:
            bsz = [2]
            ssz = [2]
        else:
            bsz = [max(1, int(round(self.maxq * bfac)))] + [max(1, int(round(self.maxq * bfac * 0.8)))] * 2
            ssz = [max(1, int(round(self.maxq * sfac)))] + [max(1, int(round(self.maxq * sfac * 0.8)))] * 2

        for lvl in range(nlev):
            if len(orders) >= self.maxo:
                break
            p = bid0 - lvl * lstep
            q = int(min(bsz[lvl], self.maxq, buy_cap))
            if q > 0 and p > 0:
                orders.append({"side": "buy", "type": "limit", "price": self._rp(p), "qty": q})
                buy_cap -= q
            if len(orders) >= self.maxo:
                break
            p = ask0 + lvl * lstep
            q = int(min(ssz[lvl], self.maxq, sell_cap))
            if q > 0 and p > 0:
                orders.append({"side": "sell", "type": "limit", "price": self._rp(p), "qty": q})
                sell_cap -= q

        # ---------------------------------------------- state update
        self.prev_mid = m
        if have_bb and have_ba:
            self.prev_bb = bb
            self.prev_ba = ba
            self.prev_bq = bq
            self.prev_aq = aq
        self.last_pos = pos
        self.last_cash = cash

        return orders[: self.maxo]
