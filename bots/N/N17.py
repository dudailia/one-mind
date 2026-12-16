import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01) or 0.01)
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = max(1, int(params.get("max_order_qty", 10)))
        self.max_orders = max(1, int(params.get("max_orders_per_tick", 10)))
        try:
            self.dec = max(0, int(round(-math.log10(self.tick)))) + 2
        except Exception:
            self.dec = 6

        # Online ridge regression of next-step mid change (in ticks) on features
        self.nf = 4
        self.prior = np.array([0.5, 0.3, 0.3, 0.0])
        self.ridge = 25.0
        self.lam = 0.995
        self.A = np.zeros((self.nf, self.nf))
        self.b = np.zeros(self.nf)
        self.x_prev = None
        self.n_obs = 0

        self.last_mid = None
        self.var = 1.0  # EWMA variance of mid change in ticks^2
        self.vol_alpha = 0.03

        # Quoting parameters (in ticks)
        self.h_base = 0.5
        self.h_vol = 0.4
        self.gamma = 2.0
        self.level_offsets = [0, 1, 3]
        self.take_margin = 1.0

    # ------------------------------------------------------------------ utils
    def fnum(self, x):
        try:
            v = float(x)
        except Exception:
            return None
        if not math.isfinite(v):
            return None
        return v

    def rp(self, p):
        return round(round(p / self.tick) * self.tick, self.dec)

    def floor_tick(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, self.dec)

    def ceil_tick(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, self.dec)

    # --------------------------------------------------------------- main api
    def on_tick(self, obs: dict) -> list:
        try:
            return self.logic(obs)
        except Exception:
            return []

    def logic(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0) or 0)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        bb = self.fnum(obs.get("best_bid"))
        ba = self.fnum(obs.get("best_ask"))
        if bb is None and len(bids) > 0:
            bb = self.fnum(bids[0][0])
        if ba is None and len(asks) > 0:
            ba = self.fnum(asks[0][0])
        mid = self.fnum(obs.get("mid"))
        if mid is None:
            if bb is not None and ba is not None:
                mid = 0.5 * (bb + ba)
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        book_ok = bb is not None and ba is not None and ba > bb
        if bb is None:
            bb = self.rp(mid - tick)
        if ba is None:
            ba = self.rp(mid + tick)
        if ba <= bb:
            ba = self.rp(bb + tick)

        # ------------------------------------------------------ features
        bq1 = 0.0
        aq1 = 0.0
        if len(bids) > 0:
            bq1 = max(0.0, self.fnum(bids[0][1]) or 0.0)
        if len(asks) > 0:
            aq1 = max(0.0, self.fnum(asks[0][1]) or 0.0)
        if bq1 + aq1 > 0 and book_ok:
            micro = (ba * bq1 + bb * aq1) / (bq1 + aq1)
        else:
            micro = mid

        w = [1.0, 0.7, 0.5, 0.35, 0.25]
        wb = 0.0
        wa = 0.0
        for i in range(min(5, len(bids))):
            q = self.fnum(bids[i][1])
            if q is not None and q > 0:
                wb += w[i] * q
        for i in range(min(5, len(asks))):
            q = self.fnum(asks[i][1])
            if q is not None and q > 0:
                wa += w[i] * q
        depth_imb = (wb - wa) / (wb + wa) if (wb + wa) > 0 else 0.0

        vols = obs.get("trade_volumes") or []
        vols = vols[-30:]
        s = 0.0
        a = 0.0
        for v in vols:
            fv = self.fnum(v)
            if fv is not None:
                s += fv
                a += abs(fv)
        flow = s / a if a > 0 else 0.0

        vol = math.sqrt(max(self.var, 1e-4))
        if self.last_mid is not None:
            last_ret = (mid - self.last_mid) / tick
        else:
            last_ret = 0.0
        lr_clip = max(3.0, 5.0 * vol)
        last_ret = max(-lr_clip, min(lr_clip, last_ret))

        mm = (micro - mid) / tick
        mm = max(-5.0, min(5.0, mm))
        x = np.array([mm, flow, depth_imb, last_ret], dtype=float)

        # ------------------------------------------------ online update
        if self.x_prev is not None and self.last_mid is not None:
            y = (mid - self.last_mid) / tick
            yc = max(-10.0 * vol - 2.0, min(10.0 * vol + 2.0, y))
            self.var = (1.0 - self.vol_alpha) * self.var + self.vol_alpha * yc * yc
            self.A = self.lam * self.A + np.outer(self.x_prev, self.x_prev)
            self.b = self.lam * self.b + self.x_prev * yc
            self.n_obs += 1

        M = self.A + self.ridge * np.eye(self.nf)
        rhs = self.b + self.ridge * self.prior
        try:
            beta = np.linalg.solve(M, rhs)
            if not np.all(np.isfinite(beta)):
                beta = self.prior
        except Exception:
            beta = self.prior

        vol = math.sqrt(max(self.var, 1e-4))
        pred = float(np.dot(x, beta))
        pcap = min(5.0, 3.0 * vol + 0.5)
        pred = max(-pcap, min(pcap, pred))

        self.x_prev = x
        self.last_mid = mid

        fair = mid + pred * tick

        # ------------------------------------------------------ quoting
        orders = []
        q = pos / float(self.max_pos) if self.max_pos > 0 else 0.0
        h = self.h_base + self.h_vol * vol
        skew = self.gamma * q * (1.0 + vol)
        r = fair - skew * tick

        bid0 = self.floor_tick(r - h * tick)
        ask0 = self.ceil_tick(r + h * tick)
        bid0 = min(bid0, self.rp(bb + tick), self.rp(ba - tick))
        ask0 = max(ask0, self.rp(ba - tick), self.rp(bb + tick))
        if bid0 >= ask0:
            bid0 = self.rp(ask0 - tick)

        buy_cap = max(0, self.max_pos - pos)
        sell_cap = max(0, self.max_pos + pos)

        # --------------------------------------- opportunistic taking
        warmed = self.n_obs > 200
        half_spread_ticks = (ba - mid) / tick
        if warmed and book_ok:
            edge_buy = pred - half_spread_ticks - skew
            edge_sell = -pred - half_spread_ticks + skew
            thresh = self.take_margin + 0.5 * vol
            if edge_buy > thresh and pos < 0.5 * self.max_pos and buy_cap > 0 and aq1 > 0:
                qty = int(min(self.max_qty, buy_cap, aq1))
                if qty > 0:
                    orders.append({"side": "buy", "type": "limit", "price": self.rp(ba), "qty": qty})
                    buy_cap -= qty
            elif edge_sell > thresh and pos > -0.5 * self.max_pos and sell_cap > 0 and bq1 > 0:
                qty = int(min(self.max_qty, sell_cap, bq1))
                if qty > 0:
                    orders.append({"side": "sell", "type": "limit", "price": self.rp(bb), "qty": qty})
                    sell_cap -= qty

        # ------------------------------------- emergency inventory cut
        if book_ok and len(orders) == 0:
            if pos >= 0.95 * self.max_pos and pred < 0.5 and bq1 > 0:
                qty = int(min(self.max_qty, bq1, pos))
                if qty > 0:
                    orders.append({"side": "sell", "type": "limit", "price": self.rp(bb), "qty": qty})
                    sell_cap -= qty
            elif pos <= -0.95 * self.max_pos and pred > -0.5 and aq1 > 0:
                qty = int(min(self.max_qty, aq1, -pos))
                if qty > 0:
                    orders.append({"side": "buy", "type": "limit", "price": self.rp(ba), "qty": qty})
                    buy_cap -= qty

        # ------------------------------------------- passive ladder
        buy_scale = max(0.0, min(1.0, 1.0 - q))
        sell_scale = max(0.0, min(1.0, 1.0 + q))
        remaining = self.max_orders - len(orders)
        n_levels = min(len(self.level_offsets), max(0, remaining // 2))

        buy_orders = []
        sell_orders = []
        for i in range(n_levels):
            off = self.level_offsets[i]
            lvl_scale = 1.0 if i == 0 else 0.7
            # bids
            if buy_cap > 0 and buy_scale > 0.05:
                qty = int(round(self.max_qty * buy_scale * lvl_scale))
                qty = max(1, min(qty, self.max_qty, buy_cap))
                p = self.rp(bid0 - off * tick)
                if p > 0 and p < ba:
                    buy_orders.append({"side": "buy", "type": "limit", "price": p, "qty": qty})
                    buy_cap -= qty
            # asks
            if sell_cap > 0 and sell_scale > 0.05:
                qty = int(round(self.max_qty * sell_scale * lvl_scale))
                qty = max(1, min(qty, self.max_qty, sell_cap))
                p = self.rp(ask0 + off * tick)
                if p > 0 and p > bb:
                    sell_orders.append({"side": "sell", "type": "limit", "price": p, "qty": qty})
                    sell_cap -= qty

        # interleave so the most important (top) levels survive truncation
        for i in range(max(len(buy_orders), len(sell_orders))):
            if i < len(buy_orders):
                orders.append(buy_orders[i])
            if i < len(sell_orders):
                orders.append(sell_orders[i])

        return orders[: self.max_orders]
