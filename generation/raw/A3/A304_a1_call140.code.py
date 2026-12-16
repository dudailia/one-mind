import math
import numpy as np


class Strategy:
    """
    Hidden-liquidity market maker.

    The strategy quotes around a fair value built from these parts:

    1. Multi-level microprice: depth-weighted book imbalance.
    2. Absorption detector: it fits how much price normally moves per unit of
       signed flow. When recent flow is strong but price lags that estimate,
       a hidden passive participant is likely absorbing it. The strategy then
       leans against the flow.
    3. Iceberg / replenishment score: if the best bid stays put while sellers
       hit it and visible size comes back, a hidden buyer is defending that
       level, and vice versa for the ask.
    4. Regime-aware drift: a short variance ratio decides whether the latest
       move tends to continue or revert.
    5. Self-toxicity feedback: the strategy works out its own fill prices from
       changes in cash and position, then measures the markout of those fills
       a few steps later. Fills that keep losing money widen the quotes.
    6. Inventory skew, layered quoting, opportunistic taking when the edge
       exceeds the cost of crossing, and a drawdown-scaled risk throttle.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100)) or 100
        self.max_q = int(params.get("max_order_qty", 10)) or 10
        self.max_orders = int(params.get("max_orders_per_tick", 10)) or 10

        self.prev_trades = []
        self.mids = []
        self.flows = []
        self.hist_cap = 300

        self.var = None
        self.prev_bb = None
        self.prev_ba = None
        self.prev_qb = None
        self.prev_qa = None
        self.depth_avg = None
        self.refill = 0.0

        self.prev_pos = 0
        self.prev_cash = None
        self.fills = []
        self.markout = 0.0
        self.markout_h = 5

        self.peak_eq = None

    # ------------------------------------------------------------------ utils
    @staticmethod
    def _finite(x):
        try:
            return x is not None and math.isfinite(float(x))
        except Exception:
            return False

    def _rp(self, px):
        return round(round(px / self.tick) * self.tick, 8)

    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        self.prev_trades = cur
        if not prev:
            return cur
        n_prev = len(prev)
        n_cur = len(cur)
        for k in range(n_prev + 1):
            overlap = n_prev - k
            if overlap > n_cur:
                continue
            if overlap == 0:
                return cur
            if prev[k:] == cur[:overlap]:
                return cur[overlap:]
        return cur

    # --------------------------------------------------------------- main api
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        mid = obs.get("mid")
        if not self._finite(mid) or float(mid) <= 0:
            return []
        mid = float(mid)
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0)) if self._finite(obs.get("cash", 0.0)) else 0.0

        bids = [(float(p), float(q)) for p, q in (obs.get("bids") or [])
                if self._finite(p) and self._finite(q) and q > 0]
        asks = [(float(p), float(q)) for p, q in (obs.get("asks") or [])
                if self._finite(p) and self._finite(q) and q > 0]

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        bb = float(bb) if self._finite(bb) else (bids[0][0] if bids else None)
        ba = float(ba) if self._finite(ba) else (asks[0][0] if asks else None)
        if bb is None or ba is None or ba <= bb:
            bb = math.floor(mid / tick) * tick
            if bb >= mid:
                bb -= tick
            ba = bb + tick
            if ba <= mid:
                ba = bb + 2 * tick
        spread = max(ba - bb, tick)

        # -------------------------------------------------------- trade flow
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        m = min(len(tp), len(tv))
        tp = [float(x) for x in tp[:m]]
        tv = [float(x) for x in tv[:m]]
        new = self._new_trades(tp, tv)
        flow = 0.0
        buy_vol = 0.0
        sell_vol = 0.0
        for _, v in new:
            if math.isfinite(v):
                flow += v
                if v > 0:
                    buy_vol += v
                else:
                    sell_vol -= v

        last_mid = self.mids[-1] if self.mids else mid
        dm = mid - last_mid
        self.mids.append(mid)
        self.flows.append(flow)
        if len(self.mids) > self.hist_cap:
            self.mids = self.mids[-self.hist_cap:]
            self.flows = self.flows[-self.hist_cap:]

        # ------------------------------------------------------- volatility
        if self.var is None:
            self.var = (0.5 * spread) ** 2
        self.var = 0.97 * self.var + 0.03 * dm * dm
        vol = max(math.sqrt(self.var), 0.5 * tick)

        # ------------------------------------------------- microprice (multi)
        wb = 0.0
        wa = 0.0
        w = 1.0
        for i in range(5):
            if i < len(bids):
                wb += w * bids[i][1]
            if i < len(asks):
                wa += w * asks[i][1]
            w *= 0.55
        imb = (wb - wa) / (wb + wa) if (wb + wa) > 0 else 0.0
        micro = mid + 0.8 * imb * spread * 0.5

        # ------------------------------------------- iceberg / refill score
        qb = bids[0][1] if bids else 0.0
        qa = asks[0][1] if asks else 0.0
        top_depth = 0.5 * (qb + qa)
        if self.depth_avg is None:
            self.depth_avg = max(top_depth, 1.0)
        self.depth_avg = 0.95 * self.depth_avg + 0.05 * max(top_depth, 1.0)
        bid_ref = 0.0
        ask_ref = 0.0
        if self.prev_bb is not None:
            if abs(bb - self.prev_bb) < 0.5 * tick and sell_vol > 0:
                # hit but replenished: net size reappearing after consumption
                bid_ref = (qb - self.prev_qb + sell_vol) / max(sell_vol, 1.0)
                bid_ref = max(-1.0, min(2.0, bid_ref)) * min(1.0, sell_vol / self.depth_avg)
            if abs(ba - self.prev_ba) < 0.5 * tick and buy_vol > 0:
                ask_ref = (qa - self.prev_qa + buy_vol) / max(buy_vol, 1.0)
                ask_ref = max(-1.0, min(2.0, ask_ref)) * min(1.0, buy_vol / self.depth_avg)
            # level lost: the defended side gave way, decay faster
            if bb < self.prev_bb - 0.5 * tick or ba > self.prev_ba + 0.5 * tick:
                self.refill *= 0.6
        self.refill = 0.85 * self.refill + 0.15 * (bid_ref - ask_ref)
        self.refill = max(-2.0, min(2.0, self.refill))
        self.prev_bb, self.prev_ba, self.prev_qb, self.prev_qa = bb, ba, qb, qa

        # --------------------------------------- absorption & regime signals
        absorb = 0.0
        regime = 0.0
        n = len(self.mids)
        if n >= 30:
            L = min(150, n - 1)
            marr = np.asarray(self.mids[-L - 1:], dtype=float)
            darr = np.diff(marr)
            farr = np.asarray(self.flows[-L:], dtype=float)
            ff = float(np.dot(farr, farr))
            beta = float(np.dot(farr, darr)) / ff if ff > 1e-9 else 0.0
            beta = max(0.0, beta)

            K = 6
            F = float(np.sum(farr[-K:]))
            D = float(marr[-1] - marr[-K - 1])
            expected = beta * F
            gap = D - expected
            if F != 0.0 and gap * F < 0.0:
                f_scale = math.sqrt(ff / L) * math.sqrt(K) + 1e-9
                conf = min(1.0, abs(F) / (2.0 * f_scale))
                cap = 3.0 * vol * math.sqrt(K)
                absorb = conf * max(-cap, min(cap, gap))

            q = 4
            v1 = float(np.var(darr))
            if v1 > 1e-12 and L > 3 * q:
                cs = np.concatenate(([0.0], np.cumsum(darr)))
                sq = cs[q:] - cs[:-q]
                vr = float(np.var(sq)) / (q * v1)
                vr = max(0.0, min(2.0, vr))
                M = float(marr[-1] - marr[-q - 1])
                regime = 0.5 * (vr - 1.0) * M

        alpha = 0.35 * absorb + 0.6 * self.refill * vol + regime
        acap = spread + 2.0 * vol
        alpha = max(-acap, min(acap, alpha))

        # ------------------------------------------ self-toxicity feedback
        if self.prev_cash is not None:
            dpos = pos - self.prev_pos
            if dpos != 0:
                px = -(cash - self.prev_cash) / dpos
                if math.isfinite(px) and abs(px - mid) < 10.0 * spread + 20 * tick:
                    self.fills.append((step, dpos, px))
        keep = []
        for s, qd, px in self.fills:
            if step - s >= self.markout_h:
                mo = (1.0 if qd > 0 else -1.0) * (mid - px) / tick
                wgt = min(1.0, abs(qd) / self.max_q)
                a = 0.1 * wgt
                self.markout = (1 - a) * self.markout + a * mo
            else:
                keep.append((s, qd, px))
        self.fills = keep[-50:]
        self.prev_pos = pos
        self.prev_cash = cash

        # ------------------------------------------------- drawdown throttle
        eq = cash + pos * mid
        if self.peak_eq is None:
            self.peak_eq = eq
        self.peak_eq = max(self.peak_eq, eq)
        dd = self.peak_eq - eq
        dd_scale = self.max_pos * max(20.0 * vol, 20.0 * tick)
        risk = 1.0 / (1.0 + max(0.0, dd) / dd_scale)
        risk = max(0.3, risk)

        # ------------------------------------------------ reservation price
        inv = pos / float(self.max_pos)
        kinv = max(2.0 * tick, 0.5 * spread + 2.0 * vol)
        r = micro + alpha - 1.8 * inv * kinv

        tox = max(0.0, -self.markout) * tick
        h = max(tick, 0.3 * spread + 0.8 * vol + 0.6 * tox)
        h *= (2.0 - risk)

        orders = []
        buy_room = self.max_pos - pos
        sell_room = self.max_pos + pos

        # ------------------------------------------------ opportunistic take
        take_thr = max(tick, 0.25 * spread) + 0.6 * vol + 0.5 * tox
        if r - ba > take_thr and buy_room > 0:
            qtop = int(asks[0][1]) if asks else self.max_q
            qty = int(min(self.max_q, buy_room, max(1, qtop), max(1, int(self.max_q * risk))))
            if qty > 0:
                orders.append({"side": "buy", "type": "limit", "price": self._rp(ba), "qty": qty})
                buy_room -= qty
        elif bb - r > take_thr and sell_room > 0:
            qtop = int(bids[0][1]) if bids else self.max_q
            qty = int(min(self.max_q, sell_room, max(1, qtop), max(1, int(self.max_q * risk))))
            if qty > 0:
                orders.append({"side": "sell", "type": "limit", "price": self._rp(bb), "qty": qty})
                sell_room -= qty

        # ---------------------------------------------------- passive layers
        bid_px = math.floor((r - h) / tick + 1e-9) * tick
        ask_px = math.ceil((r + h) / tick - 1e-9) * tick
        bid_px = min(bid_px, ba - tick)
        ask_px = max(ask_px, bb + tick)
        if bid_px >= ask_px:
            bid_px = ask_px - tick

        spacing = max(1, int(round(0.6 * vol / tick))) * tick
        base = max(1, int(round(self.max_q * risk)))
        buy_f = 1.0 - 0.8 * max(0.0, inv)
        sell_f = 1.0 - 0.8 * max(0.0, -inv)
        layer_w = [1.0, 0.8, 0.6]

        slots = self.max_orders - len(orders)
        per_side = max(0, min(3, slots // 2))
        extra = slots - 2 * per_side

        nb = per_side + (1 if extra > 0 and inv <= 0 else 0)
        ns = per_side + (1 if extra > 0 and inv > 0 else 0)
        nb = min(nb, 3)
        ns = min(ns, 3)

        for i in range(nb):
            if buy_room <= 0:
                break
            px = bid_px - i * spacing
            if px <= 0:
                break
            qty = int(max(1, round(base * buy_f * layer_w[i])))
            qty = min(qty, self.max_q, buy_room)
            if qty > 0:
                orders.append({"side": "buy", "type": "limit", "price": self._rp(px), "qty": int(qty)})
                buy_room -= qty

        for i in range(ns):
            if sell_room <= 0:
                break
            px = ask_px + i * spacing
            qty = int(max(1, round(base * sell_f * layer_w[i])))
            qty = min(qty, self.max_q, sell_room)
            if qty > 0:
                orders.append({"side": "sell", "type": "limit", "price": self._rp(px), "qty": int(qty)})
                sell_room -= qty

        return orders[: self.max_orders]
