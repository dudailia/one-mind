import math
import numpy as np


class Strategy:
    """
    Sub-second two-sided quoter. No directional view: the goal is to stay
    flat and keep the spread.

    How it works:
      - Fair value is the microprice, nudged by short-horizon signed trade flow.
      - Half-spread = noise floor + measured adverse selection. Adverse
        selection is learned online: each of our own fills is marked out a
        few steps later against the mid, and the average loss widens the quote.
      - Inventory moves the reservation price and makes sizes lopsided. The
        push grows the longer a position is held.
      - On a violent tape (vol burst, mid jump, one-sided sweep, spread
        blowout) both sides are pulled. Only the inventory-shedding side stays
        quoted, and a market order is used if the position is too large.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxpos = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))

        self.prev_mid = None
        self.prev_pos = 0
        self.prev_cash = None
        self.prev_trades = []

        self.vf = None          # fast EWMA |dmid|
        self.vs = None          # slow EWMA |dmid|
        self.spr_avg = None     # EWMA market spread
        self.avg_abs = None     # EWMA |trade size|
        self.of = 0.0           # decaying signed order flow
        self.tox = 0.0          # EWMA adverse markout per fill (price units)
        self.pending = []       # (due_step, sign, price)
        self.horizon = 4
        self.cool = 0
        self.age = 0            # steps inventory has been held with same sign
        self.last_sign = 0

    # ---------- helpers ----------
    def _floor_tick(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, 8)

    def _ceil_tick(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, 8)

    def _new_trade_count(self, cur):
        prev = self.prev_trades
        n_prev, n_cur = len(prev), len(cur)
        if n_prev == 0:
            return n_cur
        if n_cur > n_prev and cur[:n_prev] == prev:
            return n_cur - n_prev
        for shift in range(0, n_prev + 1):
            tail = prev[shift:]
            k = len(tail)
            if k <= n_cur and cur[:k] == tail:
                return n_cur - k
        return min(n_cur, 10)

    def _add(self, orders, caps, side, typ, qty, price=None):
        if len(orders) >= self.maxo:
            return
        qty = int(min(qty, self.maxq))
        if side == "buy":
            qty = min(qty, caps["buy"])
        else:
            qty = min(qty, caps["sell"])
        if qty <= 0:
            return
        o = {"side": side, "type": typ, "qty": int(qty)}
        if typ == "limit":
            if price is None or price <= 0:
                return
            o["price"] = round(float(price), 8)
        orders.append(o)
        if side == "buy":
            caps["buy"] -= qty
        else:
            caps["sell"] -= qty

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    # ---------- core ----------
    def _run(self, obs):
        tick = self.tick
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        mid = obs.get("mid")
        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)

        bb = float(bids[0][0]) if bids else float(obs.get("best_bid", mid - tick))
        ba = float(asks[0][0]) if asks else float(obs.get("best_ask", mid + tick))
        if not np.isfinite(bb) or bb <= 0:
            bb = mid - tick
        if not np.isfinite(ba) or ba <= 0:
            ba = mid + tick
        if ba <= bb:
            ba = bb + tick
        spread = max(ba - bb, tick)

        # ---- volatility state ----
        dm = 0.0 if self.prev_mid is None else mid - self.prev_mid
        adm = abs(dm)
        if self.vf is None:
            self.vf = tick
            self.vs = tick
            self.spr_avg = spread
        else:
            self.vf = 0.7 * self.vf + 0.3 * adm
            self.vs = 0.98 * self.vs + 0.02 * adm
            self.spr_avg = 0.97 * self.spr_avg + 0.03 * spread
        vs = max(self.vs, 0.25 * tick)
        vf = self.vf

        # ---- fill inference & markouts (learn how toxic our fills are) ----
        if self.prev_cash is not None:
            dpos = pos - self.prev_pos
            dcash = cash - self.prev_cash
            if dpos != 0:
                px = -dcash / dpos
                if np.isfinite(px) and abs(px - mid) < 20 * spread + 50 * tick:
                    self.pending.append((step + self.horizon, 1 if dpos > 0 else -1, px))
        if self.pending:
            keep = []
            for due, sgn_f, px in self.pending:
                if step >= due:
                    adverse = -sgn_f * (mid - px)
                    self.tox = 0.88 * self.tox + 0.12 * adverse
                else:
                    keep.append((due, sgn_f, px))
            self.pending = keep[-40:]
        self.tox = min(max(self.tox, -3 * vs), 10 * vs + 5 * tick)

        # ---- trade flow ----
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        n = min(len(tp), len(tv))
        cur = []
        if n:
            tp_s = list(tp)[-n:]
            tv_s = list(tv)[-n:]
            cur = [(float(tp_s[i]), float(tv_s[i])) for i in range(n)]
        n_new = self._new_trade_count(cur) if cur else 0
        self.prev_trades = cur
        new_vols = [v for _, v in cur[-n_new:]] if n_new > 0 else []

        if new_vols:
            m_abs = sum(abs(v) for v in new_vols) / len(new_vols)
            self.avg_abs = m_abs if self.avg_abs is None else 0.95 * self.avg_abs + 0.05 * m_abs
        avg_abs = self.avg_abs if self.avg_abs else 1.0
        flow_raw = sum(new_vols)
        self.of = 0.6 * self.of + flow_raw
        flow_n = math.tanh(self.of / (3.0 * avg_abs + 1e-9))

        # ---- book imbalance / microprice ----
        bq1 = float(bids[0][1]) if bids else 1.0
        aq1 = float(asks[0][1]) if asks else 1.0
        micro = (bb * aq1 + ba * bq1) / (bq1 + aq1) if (bq1 + aq1) > 0 else mid
        wb = sum(float(lv[1]) * w for lv, w in zip(bids[:3], (1.0, 0.5, 0.25)))
        wa = sum(float(lv[1]) * w for lv, w in zip(asks[:3], (1.0, 0.5, 0.25)))
        imb = (wb - wa) / (wb + wa) if (wb + wa) > 0 else 0.0

        lean = 0.25 + min(max(self.tox, 0.0) / (vs + tick), 1.0) * 0.25
        fair = micro + lean * flow_n * spread + 0.1 * imb * spread

        # ---- violence detection ----
        ratio = vf / (vs + 1e-12)
        jump = adm > max(3 * tick, 5 * vs)
        sweep = abs(flow_raw) > 4.0 * avg_abs
        blow = spread > 3.0 * self.spr_avg + tick
        if jump or sweep:
            self.cool = max(self.cool, 5)
        elif ratio > 2.5 or blow:
            self.cool = max(self.cool, 3)
        violent = self.cool > 0
        if self.cool > 0:
            self.cool -= 1

        # ---- inventory state ----
        sgn = (pos > 0) - (pos < 0)
        if sgn != 0 and sgn == self.last_sign:
            self.age += 1
        else:
            self.age = 0
        self.last_sign = sgn
        q = pos / float(self.maxpos)
        age_mult = 1.0 + min(self.age, 60) / 40.0

        # ---- spread & reservation ----
        h = 0.5 * tick + 0.8 * vs + 0.3 * vf + max(self.tox, 0.0) + abs(flow_n) * (vs + 0.5 * tick)
        if self.tox < 0:
            h = max(0.5 * tick, h + 0.5 * self.tox)
        if violent:
            h *= 1.5
        skew = q * (2.0 * h + 3.0 * vs + tick) * age_mult + 0.5 * q * abs(q) * spread
        if violent:
            skew *= 1.5
        res = fair - skew

        bid_px = self._floor_tick(res - h)
        ask_px = self._ceil_tick(res + h)
        bid_px = min(bid_px, self._floor_tick(ba - tick))
        ask_px = max(ask_px, self._ceil_tick(bb + tick))
        if ask_px <= bid_px:
            ask_px = round(bid_px + tick, 8)

        # ---- sizing ----
        base = float(self.maxq)
        bsz = base * max(0.0, min(1.0, 1.0 - q))
        asz = base * max(0.0, min(1.0, 1.0 + q))
        if q <= 0:
            asz *= (1.0 - 0.6 * max(0.0, flow_n))
        if q >= 0:
            bsz *= (1.0 - 0.6 * max(0.0, -flow_n))
        if pos >= 0.9 * self.maxpos:
            bsz = 0.0
        if pos <= -0.9 * self.maxpos:
            asz = 0.0

        caps = {"buy": self.maxpos - pos, "sell": self.maxpos + pos}
        orders = []

        # ---- emergency shedding ----
        hard = abs(pos) > 0.85 * self.maxpos and (self.tox > 0 or violent)
        if (violent and abs(q) > 0.6) or hard:
            target = int(0.4 * self.maxpos) if violent else int(0.7 * self.maxpos)
            excess = abs(pos) - target
            if excess > 0:
                self._add(orders, caps, "sell" if pos > 0 else "buy", "market",
                          min(excess, self.maxq))

        if violent:
            # Pull everything except the side that sheds inventory.
            if pos > 0:
                self._add(orders, caps, "sell", "limit",
                          max(1, int(round(min(pos, base)))), ask_px)
            elif pos < 0:
                self._add(orders, caps, "buy", "limit",
                          max(1, int(round(min(-pos, base)))), bid_px)
        else:
            gap = max(tick, self._ceil_tick(h + vs))
            b1 = int(round(bsz))
            a1 = int(round(asz))
            if b1 > 0:
                self._add(orders, caps, "buy", "limit", b1, bid_px)
            if a1 > 0:
                self._add(orders, caps, "sell", "limit", a1, ask_px)
            b2 = int(math.ceil(0.6 * bsz)) if bsz >= 1 else 0
            a2 = int(math.ceil(0.6 * asz)) if asz >= 1 else 0
            if b2 > 0:
                self._add(orders, caps, "buy", "limit", b2, self._floor_tick(bid_px - gap))
            if a2 > 0:
                self._add(orders, caps, "sell", "limit", a2, self._ceil_tick(ask_px + gap))
            b3 = int(math.ceil(0.4 * bsz)) if bsz >= 3 else 0
            a3 = int(math.ceil(0.4 * asz)) if asz >= 3 else 0
            if b3 > 0:
                self._add(orders, caps, "buy", "limit", b3, self._floor_tick(bid_px - 2.5 * gap))
            if a3 > 0:
                self._add(orders, caps, "sell", "limit", a3, self._ceil_tick(ask_px + 2.5 * gap))

        self.prev_mid = mid
        self.prev_pos = pos
        self.prev_cash = cash
        return orders
