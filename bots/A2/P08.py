import math
import numpy as np


class Strategy:
    """
    The ring jobber, 1992. Nobody here reads balance sheets. Prices move when
    a big man starts lifting every offer in sight. You see it before the tip
    reaches the street: the prints get fat, the bid gets thick, the volume
    swells. You buy behind him on borrowed money, add while he keeps buying,
    and the moment he starts handing stock back to the crowd (heavy volume,
    no progress, sellers hitting bids, a wall of offers) you are out first.
    Bear cartels get the same treatment, with a lighter hand.
    When the ring is quiet, you jobb: quote both sides and wait for the next
    rumour.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_o = int(params.get("max_orders_per_tick", 10))

        self.prev_p = []
        self.prev_v = []
        self.sizes = []
        self.vols = []
        self.bvs = []
        self.svs = []
        self.mids = []

        self.base = None
        self.heat = 0.0
        self.hvar = 1.0

        # operator-following book
        self.side = 0
        self.entry = 0.0
        self.entry_step = 0
        self.peak = 0.0
        self.peak_step = 0
        self.floor = 0.0
        self.target = 0
        self.last_add = -999
        self.cooldown_until = 0

    # ---------------------------------------------------------------- helpers
    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _new_trades(self, cp, cv):
        pp, pv = self.prev_p, self.prev_v
        if not pp:
            return cp, cv
        n = len(cp)
        for k in range(min(len(pp), n), 0, -1):
            if pp[-k:] == cp[:k] and pv[-k:] == cv[:k]:
                return cp[k:], cv[k:]
        return cp, cv

    def _move(self, target, pos):
        orders = []
        diff = int(target) - int(pos)
        if diff == 0:
            return orders
        side = "buy" if diff > 0 else "sell"
        left = abs(diff)
        while left > 0 and len(orders) < self.max_o:
            q = min(self.max_q, left)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            left -= q
        return orders

    def _flat_book(self):
        self.side = 0
        self.target = 0

    # --------------------------------------------------------------- main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        cp = [float(x) for x in (obs.get("trade_prices") or [])]
        cv = [float(x) for x in (obs.get("trade_volumes") or [])]

        np_, nv = self._new_trades(cp, cv)
        self.prev_p, self.prev_v = cp, cv

        # ---- the tape: who is hitting, who is lifting, how fat are the prints
        bv = sum(v for v in nv if v > 0)
        sv = -sum(v for v in nv if v < 0)
        for v in nv:
            if v != 0:
                self.sizes.append(abs(v))
        if len(self.sizes) > 400:
            self.sizes = self.sizes[-400:]
        med = float(np.median(self.sizes[-300:])) if len(self.sizes) >= 10 else 1.0
        med = max(med, 1e-9)
        big = 2.5 * med
        bbig = sum(v for v in nv if v >= big)
        sbig = sum(-v for v in nv if -v >= big)
        vol = bv + sv

        self.vols.append(vol)
        self.bvs.append(bv)
        self.svs.append(sv)
        if len(self.vols) > 400:
            self.vols = self.vols[-400:]
            self.bvs = self.bvs[-400:]
            self.svs = self.svs[-400:]

        mid = obs.get("mid")
        if mid is None or not math.isfinite(float(mid)) or float(mid) <= 0:
            mid = cp[-1] if cp else (self.mids[-1] if self.mids else None)
        if mid is None:
            return []
        mid = float(mid)
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bid_depth = float(sum(q for _, q in bids)) if bids else 0.0
        ask_depth = float(sum(q for _, q in asks)) if asks else 0.0

        # ---- what is "normal" volume in this ring
        if self.base is None:
            self.base = max(vol, 1e-6)
        base_prev = max(self.base, 1e-6)
        if step < 20:
            self.base = max(float(np.mean(self.vols)), 1e-6)
        else:
            self.base = 0.97 * self.base + 0.03 * vol

        recent = sum(self.vols[-4:])
        rb = sum(self.bvs[-4:])
        vr = recent / (4.0 * base_prev)
        bf = rb / recent if recent > 0 else 0.5

        # ---- the rumour meter: fat buyer prints and one-sided lifting
        self.heat = 0.8 * self.heat + (bbig - sbig) / max(big, 1e-9) \
            + 0.5 * (bv - sv) / base_prev
        self.hvar = 0.99 * self.hvar + 0.01 * self.heat * self.heat
        hstd = math.sqrt(max(self.hvar, 1e-6))
        hz = self.heat / hstd

        if len(self.mids) >= 10:
            d = np.diff(np.array(self.mids[-61:]))
            sig = max(float(np.std(d)), self.tick)
        else:
            sig = self.tick * 2

        if step < 30:
            return []

        run5 = mid - self.mids[-6] if len(self.mids) >= 6 else 0.0
        run4 = mid - self.mids[-5] if len(self.mids) >= 5 else 0.0

        # ================= operator long: is the big man still buying?
        if self.side == 1:
            if mid > self.peak:
                self.peak, self.peak_step = mid, step
            self.floor = max(self.floor, self.peak - 5.0 * sig)
            profit = mid - self.entry
            out = False
            if self.heat < 0:
                out = True                      # he has turned seller
            elif vr > 1.4 and bf < 0.42:
                out = True                      # heavy volume, sellers in charge
            elif vr > 1.8 and abs(run4) < 0.5 * sig and self.peak - self.entry > 2 * sig:
                out = True                      # churning at the top: distribution
            elif ask_depth > 2.5 * max(bid_depth, 1.0) and profit > 0:
                out = True                      # a wall of his stock on offer
            elif mid < self.floor:
                out = True                      # support gone
            elif step - self.entry_step > 80 or step - self.peak_step > 30:
                out = True                      # badla interest eats a dead tip
            if out:
                self._flat_book()
                self.cooldown_until = step + 10
            else:
                if (bbig > 0 and bv > sv * 1.5 and mid > self.entry
                        and step - self.last_add >= 2 and self.target < self.max_pos):
                    self.target = min(self.max_pos, self.target + 20)
                    self.last_add = step
            return self._move(self.target, pos)

        # ================= bear cartel short: same rules, mirrored
        if self.side == -1:
            if mid < self.peak:
                self.peak, self.peak_step = mid, step
            self.floor = min(self.floor, self.peak + 5.0 * sig)
            profit = self.entry - mid
            out = False
            if self.heat > 0:
                out = True
            elif vr > 1.4 and bf > 0.58:
                out = True
            elif vr > 1.8 and abs(run4) < 0.5 * sig and self.entry - self.peak > 2 * sig:
                out = True
            elif bid_depth > 2.5 * max(ask_depth, 1.0) and profit > 0:
                out = True
            elif mid > self.floor:
                out = True
            elif step - self.entry_step > 60 or step - self.peak_step > 25:
                out = True
            if out:
                self._flat_book()
                self.cooldown_until = step + 10
            else:
                if (sbig > 0 and sv > bv * 1.5 and mid < self.entry
                        and step - self.last_add >= 2 and self.target > -60):
                    self.target = max(-60, self.target - 15)
                    self.last_add = step
            return self._move(self.target, pos)

        # ================= flat: watch for the big man
        if step >= self.cooldown_until:
            recent_lo = min(self.mids[-8:])
            recent_hi = max(self.mids[-8:])
            if (hz > 2.5 and self.heat > 2.0 and vr > 1.7 and bf > 0.6
                    and 0 <= run5 < 8 * sig and bid_depth >= 0.7 * ask_depth):
                self.side = 1
                self.entry = best_ask if best_ask else mid
                self.entry_step = step
                self.peak, self.peak_step = mid, step
                self.floor = recent_lo - sig
                self.target = 40
                self.last_add = step
                return self._move(self.target, pos)
            if (hz < -2.8 and self.heat < -2.0 and vr > 1.9 and bf < 0.37
                    and -8 * sig < run5 <= 0 and ask_depth >= 0.7 * bid_depth):
                self.side = -1
                self.entry = best_bid if best_bid else mid
                self.entry_step = step
                self.peak, self.peak_step = mid, step
                self.floor = recent_hi + sig
                self.target = -30
                self.last_add = step
                return self._move(self.target, pos)

        quiet = vr < 1.3 and abs(hz) < 1.2
        if not quiet:
            # tape is stirring but no clean tip yet: don't sit on jobbing stock
            if pos != 0:
                return self._move(0, pos)
            return []

        # ================= quiet ring: jobb the spread
        if best_bid is None or best_ask is None:
            return self._move(0, pos) if abs(pos) > 20 else []
        best_bid = float(best_bid)
        best_ask = float(best_ask)
        spread = best_ask - best_bid
        if not (math.isfinite(spread) and spread >= 2 * self.tick - 1e-9):
            return self._move(0, pos) if abs(pos) > 20 else []

        orders = []
        inside = spread >= 3 * self.tick - 1e-9
        bp = best_bid + self.tick if inside else best_bid
        ap = best_ask - self.tick if inside else best_ask
        bq = 3 if pos < 15 else 0
        aq = 3 if pos > -15 else 0
        if pos > 6:
            aq = min(self.max_q, aq + 3)
        elif pos < -6:
            bq = min(self.max_q, bq + 3)
        if bq > 0 and bp < ap:
            orders.append({"side": "buy", "type": "limit", "price": self._rt(bp), "qty": int(bq)})
        if aq > 0 and ap > bp:
            orders.append({"side": "sell", "type": "limit", "price": self._rt(ap), "qty": int(aq)})
        return orders
