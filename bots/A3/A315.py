import math
import numpy as np


class Strategy:
    """
    Flow-Elasticity Market Maker.

    Idea: the market's price response to aggressive order flow (a running
    estimate of impact per signed share) is used as a baseline. Each step we
    compare the recent realised price move against the move that recent flow
    *should* have produced. The residual says something about passive liquidity:
      - Heavy buying but price lagging means hidden sellers are absorbing it,
        which is bearish.
      - Price rising more than flow justifies means passive bids are stepping
        up, which is bullish.
    This residual is blended with a depth-decayed book imbalance and the L1
    microprice to form a short-horizon fair value. We quote passively around it
    with inventory-aware skew and size. We cross the spread only when the fair
    value clears the far touch by a margin, or to shed excess inventory.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.last_mid = None
        self.var_dm = None          # EWMA variance of mid changes
        self.lam = None             # EWMA impact per signed share
        self.resid_ema = 0.0        # smoothed elasticity residual
        self.level_w = [1.0, 0.6, 0.36, 0.22, 0.13]

    # ---------------- helpers ----------------
    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, 2)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, 2)

    @staticmethod
    def _ok(x):
        try:
            return x is not None and math.isfinite(float(x))
        except Exception:
            return False

    # ---------------- main ----------------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        tick = self.tick

        if not (self._ok(bb) and self._ok(ba)):
            return []
        bb = float(bb)
        ba = float(ba)
        if bb <= 0 or ba <= bb:
            return []
        mid = 0.5 * (bb + ba)
        spread = ba - bb

        # ---- volatility of mid ----
        if self.last_mid is not None:
            dm = mid - self.last_mid
            if self.var_dm is None:
                self.var_dm = dm * dm
            else:
                self.var_dm = 0.95 * self.var_dm + 0.05 * dm * dm
        self.last_mid = mid
        vol = math.sqrt(self.var_dm) if self.var_dm is not None else spread * 0.5
        vol = max(vol, 0.5 * tick)

        # ---- book: depth-decayed imbalance and microprice ----
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = 0.0
        aq = 0.0
        for i, lv in enumerate(bids[:5]):
            bq += self.level_w[i] * float(lv[1])
        for i, lv in enumerate(asks[:5]):
            aq += self.level_w[i] * float(lv[1])
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        micro = mid
        if bids and asks:
            q1b = float(bids[0][1])
            q1a = float(asks[0][1])
            if q1b + q1a > 0:
                micro = (bb * q1a + ba * q1b) / (q1a + q1b)
        l1_ask_qty = int(asks[0][1]) if asks else self.max_qty
        l1_bid_qty = int(bids[0][1]) if bids else self.max_qty

        # ---- flow elasticity residual ----
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        n = min(len(tp), len(tv))
        resid = 0.0
        if n >= 8:
            p = np.asarray(tp[-n:], dtype=float)
            v = np.asarray(tv[-n:], dtype=float)
            dp = np.diff(p)
            vv = v[1:]
            den = float(np.dot(vv, vv))
            if den > 0:
                lam_inst = float(np.dot(dp, vv)) / den
                lam_inst = max(lam_inst, 0.0)
                if self.lam is None:
                    self.lam = lam_inst
                else:
                    self.lam = 0.97 * self.lam + 0.03 * lam_inst
            if self.lam is not None:
                k = min(15, n - 1)
                net = float(np.sum(v[-k:]))
                move = float(p[-1] - p[-1 - k])
                expected = self.lam * net
                resid = move - expected
                cap = 2.0 * max(spread, 2.0 * vol)
                resid = max(-cap, min(cap, resid))
        self.resid_ema = 0.7 * self.resid_ema + 0.3 * resid

        # ---- fair value ----
        alpha = (0.6 * (micro - mid)
                 + 0.3 * imb * 0.5 * spread
                 + 0.25 * self.resid_ema)
        q = pos / float(self.max_pos)
        skew = q * max(spread, 2.0 * vol) * 1.5
        fair = mid + alpha - skew

        orders = []
        pend_buy = 0
        pend_sell = 0

        def room_buy():
            return self.max_pos - pos - pend_buy

        def room_sell():
            return self.max_pos + pos - pend_sell

        # ---- risk: shed inventory aggressively when near limits ----
        hard = int(0.8 * self.max_pos)
        if pos > hard:
            qty = min(self.max_qty, pos - int(0.6 * self.max_pos))
            if qty > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._rp(bb), "qty": int(qty)})
                pend_sell += qty
        elif pos < -hard:
            qty = min(self.max_qty, -pos - int(0.6 * self.max_pos))
            if qty > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._rp(ba), "qty": int(qty)})
                pend_buy += qty

        # ---- opportunistic taking when edge clears the far touch ----
        take_margin = max(tick, 0.3 * vol)
        if fair - ba > take_margin and room_buy() > 0:
            qty = min(self.max_qty, room_buy(), max(1, l1_ask_qty))
            orders.append({"side": "buy", "type": "limit",
                           "price": self._rp(ba), "qty": int(qty)})
            pend_buy += qty
        elif bb - fair > take_margin and room_sell() > 0:
            qty = min(self.max_qty, room_sell(), max(1, l1_bid_qty))
            orders.append({"side": "sell", "type": "limit",
                           "price": self._rp(bb), "qty": int(qty)})
            pend_sell += qty

        # ---- passive quotes ----
        h = max(tick, 0.35 * spread, 0.8 * vol)
        bid1 = min(self._floor(fair - h), self._rp(ba - tick))
        ask1 = max(self._ceil(fair + h), self._rp(bb + tick))
        if ask1 <= bid1:
            ask1 = self._rp(bid1 + tick)

        step_out = max(tick, self._rp(h))
        bid2 = self._rp(bid1 - step_out)
        ask2 = self._rp(ask1 + step_out)

        base = self.max_qty
        buy_sz1 = int(round(base * max(0.0, min(1.0, 0.6 - 0.8 * q))))
        sell_sz1 = int(round(base * max(0.0, min(1.0, 0.6 + 0.8 * q))))
        buy_sz2 = int(round(base * max(0.0, min(1.0, 1.0 - 0.5 * q))))
        sell_sz2 = int(round(base * max(0.0, min(1.0, 1.0 + 0.5 * q))))

        for side, price, sz in (("buy", bid1, buy_sz1), ("sell", ask1, sell_sz1),
                                ("buy", bid2, buy_sz2), ("sell", ask2, sell_sz2)):
            if len(orders) >= self.max_orders or price <= 0:
                break
            if side == "buy":
                qty = min(sz, self.max_qty, room_buy())
                if qty > 0 and price < ba:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": float(price), "qty": int(qty)})
                    pend_buy += qty
            else:
                qty = min(sz, self.max_qty, room_sell())
                if qty > 0 and price > bb:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": float(price), "qty": int(qty)})
                    pend_sell += qty

        return orders[: self.max_orders]
