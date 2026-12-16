import math
import numpy as np


class Strategy:
    """
    Absorption-aware, self-calibrating quoting strategy.

    Ideas:
    1. Flow absorption: compare signed aggressive flow with how far price
       actually moved. Strong buying with no upward move suggests a hidden
       seller is absorbing it, so fade the flow. A large move on balanced
       flow is treated as weak continuation.
    2. Depth-weighted fair value: blend the top-of-book microprice with a
       decaying-weight imbalance across all visible levels.
    3. Markout feedback: infer our own fills from position and cash changes,
       measure where the mid is H steps later, and widen quotes when we are
       being picked off or tighten them when fills are profitable.
    4. Convex inventory skew: inventory pressure rises nonlinearly near the
       limit. Taking liquidity is opportunistic and only on large edge.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100)) or 100
        self.max_q = int(params.get("max_order_qty", 10)) or 10
        self.max_orders = int(params.get("max_orders_per_tick", 10)) or 10

        self.last_mid = None
        self.last_pos = None
        self.last_cash = None
        self.vol = 2.0 * self.tick
        self.spread_avg = 2.0 * self.tick

        self.pending = []
        self.horizon = 8
        self.wmult = 1.0
        self.mk_ewma = 0.0

        self.lvl_w = [1.0, 0.6, 0.36, 0.22, 0.13]

    # ------------------------------------------------------------------ #
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    # ------------------------------------------------------------------ #
    @staticmethod
    def _ok(x):
        try:
            return x is not None and math.isfinite(float(x)) and float(x) > 0
        except Exception:
            return False

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 8)

    def _floor_tick(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, 8)

    def _ceil_tick(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, 8)

    # ------------------------------------------------------------------ #
    def _run(self, obs):
        tick = self.tick
        step = int(obs.get("step", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._ok(bb) and len(bids) > 0:
            bb = bids[0][0]
        if not self._ok(ba) and len(asks) > 0:
            ba = asks[0][0]
        mid = obs.get("mid")
        if not self._ok(mid):
            if self._ok(bb) and self._ok(ba):
                mid = 0.5 * (float(bb) + float(ba))
            elif self._ok(self.last_mid):
                mid = self.last_mid
            else:
                return []
        mid = float(mid)
        bb = float(bb) if self._ok(bb) else mid - tick
        ba = float(ba) if self._ok(ba) else mid + tick
        if ba <= bb:
            bb, ba = mid - tick, mid + tick
        spread = max(ba - bb, tick)

        # ---------- volatility / spread estimates ----------
        if self.last_mid is not None:
            d = abs(mid - self.last_mid)
            self.vol = 0.97 * self.vol + 0.03 * d
        self.vol = max(self.vol, 0.5 * tick)
        self.spread_avg = 0.98 * self.spread_avg + 0.02 * spread
        vol = self.vol

        # ---------- fill inference and markout feedback ----------
        if self.last_pos is not None:
            dpos = pos - self.last_pos
            if dpos != 0:
                dcash = cash - self.last_cash
                px = -dcash / dpos
                if not (math.isfinite(px) and 0.5 * mid < px < 1.5 * mid):
                    px = self.last_mid if self.last_mid else mid
                self.pending.append((step, dpos, px))
                if len(self.pending) > 200:
                    self.pending = self.pending[-200:]

        if self.pending:
            keep = []
            for (s, dq, px) in self.pending:
                if step - s >= self.horizon:
                    mk = math.copysign(1.0, dq) * (mid - px) / tick
                    mk = max(-10.0, min(10.0, mk))
                    wgt = min(1.0, abs(dq) / max(1, self.max_q))
                    self.mk_ewma = 0.9 * self.mk_ewma + 0.1 * mk
                    adj = math.exp(-0.04 * wgt * (mk - 0.4))
                    self.wmult = max(0.6, min(3.0, self.wmult * adj))
                else:
                    keep.append((s, dq, px))
            self.pending = keep

        # ---------- depth-weighted fair value ----------
        bq = 0.0
        aq = 0.0
        for i, lv in enumerate(bids[:5]):
            try:
                bq += self.lvl_w[i] * max(0.0, float(lv[1]))
            except Exception:
                pass
        for i, lv in enumerate(asks[:5]):
            try:
                aq += self.lvl_w[i] * max(0.0, float(lv[1]))
            except Exception:
                pass
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        try:
            bq1 = float(bids[0][1]) if bids else 0.0
            aq1 = float(asks[0][1]) if asks else 0.0
        except Exception:
            bq1 = aq1 = 0.0
        if bq1 + aq1 > 0:
            micro = (bb * aq1 + ba * bq1) / (bq1 + aq1)
        else:
            micro = mid
        fv = 0.5 * micro + 0.5 * (mid + imb * 0.5 * spread)

        # ---------- flow absorption signal ----------
        signal = 0.0
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        n = min(len(tp), len(tv), 30)
        if n >= 5:
            p = np.asarray(tp[-n:], dtype=float)
            v = np.asarray(tv[-n:], dtype=float)
            if np.all(np.isfinite(p)) and np.all(np.isfinite(v)):
                tot = float(np.sum(np.abs(v)))
                if tot > 0:
                    F = float(np.sum(v)) / tot
                    dP = float(p[-1] - p[0])
                    dPn = dP / (vol * math.sqrt(n) + tick)
                    resp = math.copysign(1.0, F) * dPn if F != 0 else 0.0
                    if abs(F) > 0.25:
                        # Flow failed to move price, so fade it.
                        absorb = -F * max(0.0, min(1.5, 0.5 - resp))
                        signal += absorb * max(vol, tick) * 1.5
                    else:
                        # Price moved on balanced flow: mild continuation.
                        signal += 0.25 * max(-1.0, min(1.0, dPn)) * max(vol, tick)

                    # Very recent burst versus older baseline (exhaustion).
                    k = min(5, n)
                    recent = float(np.sum(v[-k:]))
                    rtot = float(np.sum(np.abs(v[-k:])))
                    if rtot > 0 and abs(F) > 0.4:
                        fr = recent / rtot
                        if fr * F < 0:
                            signal += 0.5 * fr * max(vol, tick)
        signal = max(-3.0 * spread, min(3.0 * spread, signal))

        # ---------- reservation price with convex inventory skew ----------
        q = pos / float(self.max_pos)
        h = max(tick, self.wmult * (0.35 * spread + 0.6 * vol))
        skew = (q + 0.6 * q * q * q) * (1.5 * h + 2.0 * vol)
        res = fv + signal - skew

        orders = []
        buy_cap = max(0, self.max_pos - pos)
        sell_cap = max(0, self.max_pos + pos)

        # ---------- opportunistic taking ----------
        take_th = self.wmult * max(0.75 * spread, 2.0 * vol) + tick
        if res - ba > take_th and buy_cap > 0:
            avail = int(asks[0][1]) if asks else self.max_q
            qty = int(min(self.max_q // 2 + 1, buy_cap, max(1, avail)))
            if qty > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._round(ba), "qty": qty})
                buy_cap -= qty
        elif bb - res > take_th and sell_cap > 0:
            avail = int(bids[0][1]) if bids else self.max_q
            qty = int(min(self.max_q // 2 + 1, sell_cap, max(1, avail)))
            if qty > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._round(bb), "qty": qty})
                sell_cap -= qty

        # ---------- passive quotes ----------
        bid1 = self._floor_tick(res - h)
        ask1 = self._ceil_tick(res + h)
        bid1 = min(bid1, self._round(ba - tick))
        ask1 = max(ask1, self._round(bb + tick))
        if bid1 >= ask1:
            bid1 = self._round(ask1 - tick)

        # Size shading: shrink the side that would increase inventory.
        bfrac = max(0.0, min(1.0, 1.0 - max(0.0, q)) ** 1.5) if q > 0 else 1.0
        afrac = max(0.0, min(1.0, 1.0 + min(0.0, q)) ** 1.5) if q < 0 else 1.0
        bsz = int(round(self.max_q * bfrac))
        asz = int(round(self.max_q * afrac))

        gap = max(1, int(round(h / tick)))
        layers = [(0, 1.0), (gap, 1.0), (2 * gap + 1, 0.6)]

        for off, frac in layers:
            if len(orders) >= self.max_orders:
                break
            qty = min(int(round(bsz * frac)), buy_cap, self.max_q)
            px = self._round(bid1 - off * tick)
            if qty > 0 and px > 0:
                orders.append({"side": "buy", "type": "limit", "price": px, "qty": int(qty)})
                buy_cap -= qty
            if len(orders) >= self.max_orders:
                break
            qty = min(int(round(asz * frac)), sell_cap, self.max_q)
            px = self._round(ask1 + off * tick)
            if qty > 0 and px > 0:
                orders.append({"side": "sell", "type": "limit", "price": px, "qty": int(qty)})
                sell_cap -= qty

        # ---------- inventory relief near limits ----------
        if abs(q) >= 0.85 and len(orders) < self.max_orders:
            if q > 0 and sell_cap > 0 and signal <= 0.5 * spread:
                qty = min(self.max_q // 2, sell_cap)
                if qty > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._round(max(bb + tick, ask1 - gap * tick)),
                                   "qty": int(qty)})
            elif q < 0 and buy_cap > 0 and signal >= -0.5 * spread:
                qty = min(self.max_q // 2, buy_cap)
                if qty > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._round(min(ba - tick, bid1 + gap * tick)),
                                   "qty": int(qty)})

        # ---------- state update ----------
        self.last_mid = mid
        self.last_pos = pos
        self.last_cash = cash

        return orders[: self.max_orders]
