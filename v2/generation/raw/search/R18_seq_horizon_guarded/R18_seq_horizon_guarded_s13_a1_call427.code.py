# Strategy: Quote-revision pressure trader that follows passive limit-order "stepping" (best bid ratcheting up or best ask stepping down inside the spread without trades driving it), discounts trade-driven and retreating quote moves, and holds the resulting directional bet for 1-10 steps with decay, flip, adverse-move and hold-cap exits.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))

        self.prev_bid = None
        self.prev_ask = None
        self.prev_mid = None
        self.prev_tp = []
        self.prev_tv = []

        self.ef = 0.0          # fast EMA of quote-revision pressure
        self.v = 1e-4          # EWMA of ef^2 for normalisation
        self.vol = 0.0         # EWMA of |mid change|
        self.nobs = 0

        self.hold = 0
        self.dir = 0
        self.entry = None
        self.prev_pos = 0
        self.cool = {1: 0, -1: 0}

    # ---------- helpers ----------
    def _new_trades(self, tp, tv):
        n = len(tp)
        pn = len(self.prev_tp)
        if n == 0:
            return [], []
        if pn == 0:
            return [], []
        if n > pn and tp[:pn] == self.prev_tp and tv[:pn] == self.prev_tv:
            return tp[pn:], tv[pn:]
        # find shift k so that prev[k:] == cur[:pn-k]
        maxk = min(pn, 50)
        for k in range(0, maxk + 1):
            m = pn - k
            if m <= 0:
                return tp, tv
            if m > n:
                continue
            if self.prev_tp[k:] == tp[:m] and self.prev_tv[k:] == tv[:m]:
                return tp[m:], tv[m:]
        return tp, tv

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        tick = self.tick
        mid = float(obs.get("mid", 0.0) or 0.0)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        spread = float(obs.get("spread", 0.0) or 0.0)
        bb = float(bids[0][0]) if bids else float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(asks[0][0]) if asks else float(obs.get("best_ask", 0.0) or 0.0)
        if bb <= 0 and mid > 0:
            bb = mid - max(spread, tick) / 2.0
        if ba <= 0 and mid > 0:
            ba = mid + max(spread, tick) / 2.0
        if mid <= 0:
            mid = (bb + ba) / 2.0 if bb > 0 and ba > 0 else 0.0
        pos = int(obs.get("position", 0) or 0)

        tp = list(obs.get("trade_prices") or [])
        tv = list(obs.get("trade_volumes") or [])
        ntp, ntv = self._new_trades(tp, tv)
        buy_vol = sum(x for x in ntv if x > 0)
        sell_vol = -sum(x for x in ntv if x < 0)
        self.prev_tp, self.prev_tv = tp, tv

        # ---- quote-revision pressure ----
        raw = 0.0
        if self.prev_bid is not None and mid > 0:
            db = max(-3.0, min(3.0, round((bb - self.prev_bid) / tick)))
            da = max(-3.0, min(3.0, round((ba - self.prev_ask) / tick)))
            # bid side
            if db > 0:          # passive buyer stepping up (improvement)
                raw += 1.0 * db
            elif db < 0:        # bid retreat: cancellation vs trade-driven depletion
                raw += (0.2 if sell_vol > 0 else 0.6) * db
            # ask side
            if da < 0:          # passive seller stepping down (improvement)
                raw += 1.0 * da
            elif da > 0:        # ask retreat
                raw += (0.2 if buy_vol > 0 else 0.6) * da
            # one-sided spread compression is a stronger commitment
            if db > 0 and da >= 0:
                raw += 0.3
            elif da < 0 and db <= 0:
                raw -= 0.3

            dm = abs(mid - self.prev_mid)
            self.vol = dm if self.nobs < 2 else self.vol + 0.05 * (dm - self.vol)

        self.prev_bid, self.prev_ask, self.prev_mid = bb, ba, mid
        self.nobs += 1

        self.ef += 0.4 * (raw - self.ef)
        self.v += 0.02 * (self.ef * self.ef - self.v)
        z = self.ef / math.sqrt(max(self.v, 1e-6))
        if self.nobs < 15 or mid <= 0:
            return []

        # ---- position bookkeeping ----
        sgn = 1 if pos > 0 else (-1 if pos < 0 else 0)
        if sgn == 0:
            self.hold = 0
            self.dir = 0
            self.entry = None
        else:
            if sgn != self.dir:
                self.dir = sgn
                self.hold = 0
                self.entry = mid
            else:
                self.hold += 1
                if abs(pos) > abs(self.prev_pos) and self.entry is not None:
                    add = abs(pos) - abs(self.prev_pos)
                    self.entry = (self.entry * abs(self.prev_pos) + mid * add) / abs(pos)
        self.prev_pos = pos
        for d in (1, -1):
            if self.cool[d] > 0:
                self.cool[d] -= 1

        # ---- target ----
        zs = 1 if z > 0 else -1
        az = abs(z)
        target = 0
        if az > 1.0 or (sgn != 0 and zs == sgn and az > 0.4):
            frac = min(1.0, max(0.0, (az - 0.4) / 2.2))
            target = zs * int(round(self.maxp * frac))
            if target != 0 and self.cool[zs] > 0:
                target = 0

        urgent = False
        if sgn != 0:
            if self.hold >= 10:
                target = 0
                self.cool[sgn] = 3
                urgent = True
            elif self.entry is not None:
                adverse = (self.entry - mid) * sgn
                lim = max(3 * tick, 3.0 * self.vol * math.sqrt(self.hold + 1))
                if adverse > lim:
                    target = 0
                    self.cool[sgn] = 3
                    urgent = True
            if target != 0 and (target > 0) != (sgn > 0):
                urgent = True  # flip

        target = max(-self.maxp, min(self.maxp, target))
        diff = target - pos
        if diff == 0:
            return []
        if target != 0 and abs(diff) < 3:
            return []

        side = "buy" if diff > 0 else "sell"
        remaining = min(abs(diff), 3 * self.maxq if urgent else 2 * self.maxq)
        orders = []
        price = ba if side == "buy" else bb
        price = round(price / tick) * tick
        while remaining > 0 and len(orders) < self.maxo:
            q = min(self.maxq, remaining)
            if urgent:
                orders.append({"side": side, "type": "market", "qty": int(q)})
            else:
                orders.append({"side": side, "type": "limit", "price": float(price), "qty": int(q)})
            remaining -= q
        return orders
