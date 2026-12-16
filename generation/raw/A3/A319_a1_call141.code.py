import math
import numpy as np


class Strategy:
    """
    Flow-Persistence / Absorption Quoter with self-calibrating toxicity.

    Fair value is the sum of three components:
      1. Depth-decayed book microprice: a weighted imbalance over 5 levels.
      2. Meta-order continuation: per-share impact k is estimated online by
         regressing trade-price changes on signed trade sizes. Signed-flow
         autocorrelation rho is estimated the same way. Expected future
         impact is roughly k * rho * recent signed flow.
      3. Absorption residual: the price move NOT explained by flow
         (actual - k*flow) reveals hidden passive liquidity. For example,
         heavy buying with no price rise suggests a hidden seller.

    The quote width self-calibrates from the markouts of our own fills.
    Toxic fills widen the quotes and benign fills tighten them. Inventory
    is skewed with a linear plus cubic penalty. Clear mispricings are
    taken with marketable limits.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_o = int(params.get("max_orders_per_tick", 10))

        self.last_mid = None
        self.var = (2.0 * self.tick) ** 2
        self.last_pos = 0
        self.pending = []          # (step, dpos, mid at fill)
        self.horizon = 6
        self.tox = 0.0             # EWMA markout per share (price units)
        self.k_ewma = 0.0
        self.rho_ewma = 0.0
        self.flow_ewma = 0.0

    # ---------- helpers ----------
    def _px(self, x):
        return round(round(x / self.tick) * self.tick, 8)

    def _floor_px(self, x):
        return round(math.floor(x / self.tick + 1e-9) * self.tick, 8)

    def _ceil_px(self, x):
        return round(math.ceil(x / self.tick - 1e-9) * self.tick, 8)

    @staticmethod
    def _ok(x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        if not (self._ok(bb) and self._ok(ba)) or ba <= bb:
            self.last_pos = pos
            return []
        bb = float(bb)
        ba = float(ba)
        if not self._ok(mid):
            mid = 0.5 * (bb + ba)
        mid = float(mid)
        spread = ba - bb

        # ---- volatility (EWMA of mid changes) ----
        if self.last_mid is not None:
            dm = mid - self.last_mid
            self.var = 0.97 * self.var + 0.03 * dm * dm
        self.last_mid = mid
        sigma = max(math.sqrt(self.var), tick)

        # ---- fill detection and markout-based toxicity ----
        dpos = pos - self.last_pos
        if dpos != 0:
            self.pending.append((step, dpos, mid))
        self.last_pos = pos
        keep = []
        for (s0, d0, m0) in self.pending:
            if step - s0 >= self.horizon:
                mk = (1.0 if d0 > 0 else -1.0) * (mid - m0)
                w = min(1.0, abs(d0) / 10.0) * 0.12
                self.tox = (1.0 - w) * self.tox + w * mk
            else:
                keep.append((s0, d0, m0))
        self.pending = keep[-200:]

        # ---- depth-decayed microprice ----
        db = 0.0
        da = 0.0
        for i, lvl in enumerate(bids[:5]):
            try:
                db += float(lvl[1]) * math.exp(-0.5 * i)
            except Exception:
                pass
        for i, lvl in enumerate(asks[:5]):
            try:
                da += float(lvl[1]) * math.exp(-0.5 * i)
            except Exception:
                pass
        imb = (db - da) / (db + da) if (db + da) > 0 else 0.0
        fair = mid + 0.45 * spread * imb

        # ---- flow persistence and absorption ----
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        n = min(len(tp), len(tv))
        cont = 0.0
        absorb = 0.0
        if n >= 12:
            p = np.asarray(tp[-n:], dtype=float)
            v = np.asarray(tv[-n:], dtype=float)
            if np.all(np.isfinite(p)) and np.all(np.isfinite(v)):
                dp = np.diff(p)
                vv = v[1:]
                den = float(np.dot(vv, vv))
                if den > 0:
                    k = max(0.0, float(np.dot(dp, vv)) / den)
                    self.k_ewma = 0.9 * self.k_ewma + 0.1 * k
                # sign autocorrelation of flow (meta-order persistence)
                sg = np.sign(v)
                a, b = sg[:-1], sg[1:]
                dd = float(np.dot(a, a))
                if dd > 0:
                    rho = float(np.dot(a, b)) / dd
                    self.rho_ewma = 0.9 * self.rho_ewma + 0.1 * rho
                rho_c = min(max(self.rho_ewma, 0.0), 0.9)
                kk = self.k_ewma

                w = min(15, n - 1)
                recent_flow = float(np.sum(v[-w:]))
                self.flow_ewma = 0.7 * self.flow_ewma + 0.3 * recent_flow
                cont = kk * rho_c * self.flow_ewma
                cont = max(-3.0 * sigma, min(3.0 * sigma, cont))

                actual = float(p[-1] - p[-1 - w])
                resid = actual - kk * recent_flow
                absorb = 0.3 * max(-3.0 * sigma, min(3.0 * sigma, resid))

        fair = fair + cont + absorb

        # ---- inventory-skewed reservation price ----
        q = pos / float(self.max_pos)
        skew_unit = 1.5 * sigma + 0.5 * spread
        reservation = fair - skew_unit * (1.6 * q + 2.5 * q ** 3)

        # ---- quote width ----
        tox_mult = 1.0 - 1.5 * self.tox / sigma
        tox_mult = min(3.0, max(0.7, tox_mult))
        half = max(tick, 0.55 * sigma * tox_mult, 0.35 * spread)

        orders = []
        buy_room = self.max_pos - pos
        sell_room = self.max_pos + pos

        # ---- emergency inventory relief ----
        if abs(pos) > 0.88 * self.max_pos:
            qty = min(self.max_q, abs(pos) - int(0.75 * self.max_pos))
            if qty > 0:
                if pos > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._px(bb), "qty": int(qty)})
                    sell_room -= qty
                else:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._px(ba), "qty": int(qty)})
                    buy_room -= qty

        # ---- opportunistic taking on clear mispricing ----
        take_thr = max(2.0 * tick, 1.1 * sigma * tox_mult)
        if reservation - ba > take_thr and pos < 0.6 * self.max_pos and buy_room > 0:
            avail = int(asks[0][1]) if asks else self.max_q
            qty = min(self.max_q, max(1, avail), buy_room)
            if qty > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._px(ba), "qty": int(qty)})
                buy_room -= qty
        elif bb - reservation > take_thr and pos > -0.6 * self.max_pos and sell_room > 0:
            avail = int(bids[0][1]) if bids else self.max_q
            qty = min(self.max_q, max(1, avail), sell_room)
            if qty > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._px(bb), "qty": int(qty)})
                sell_room -= qty

        # ---- passive layered quotes ----
        bid0 = self._floor_px(reservation - half)
        ask0 = self._ceil_px(reservation + half)
        bid0 = min(bid0, self._px(ba - tick))
        ask0 = max(ask0, self._px(bb + tick))
        if ask0 <= bid0:
            ask0 = self._px(bid0 + tick)

        gap = max(tick, self._px(0.6 * sigma))
        n_layers = 3
        # size tapers with inventory on the side that would add to it
        base_buy = max(1, int(round(self.max_q * (1.0 - max(0.0, q)) ** 1.5)))
        base_sell = max(1, int(round(self.max_q * (1.0 - max(0.0, -q)) ** 1.5)))
        sizes = [1.0, 0.8, 0.6]

        for i in range(n_layers):
            if len(orders) >= self.max_o:
                break
            if buy_room > 0:
                qty = min(self.max_q, buy_room, max(1, int(base_buy * sizes[i])))
                px = self._px(bid0 - i * gap)
                if qty > 0 and px > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": px, "qty": int(qty)})
                    buy_room -= qty
            if len(orders) >= self.max_o:
                break
            if sell_room > 0:
                qty = min(self.max_q, sell_room, max(1, int(base_sell * sizes[i])))
                px = self._px(ask0 + i * gap)
                if qty > 0 and px > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": px, "qty": int(qty)})
                    sell_room -= qty

        return orders[: self.max_o]
