import math
import numpy as np


class Strategy:
    """
    Absorption-Residual Quoting with Liquidity-Vacuum Tilt.

    Idea:
      1. Estimate online "how far price should move per share of aggressive flow"
         (an adaptive impact coefficient, lambda).
      2. Each step, compare the actual mid move with the move predicted by the
         observed signed flow. The residual shows hidden pressure. Heavy buying
         that fails to lift price points to a passive seller absorbing it, which
         is bearish. A rise with little buying points to a vacuum, which is bullish.
         The smoothed, volatility-normalised residual is the main alpha.
      3. Read the book's shape, not just its sizes: distance-decayed depth tilt
         plus a "vacuum" term (the side whose 5 levels are sparser in price is
         easier to push through).
      4. Quote two layers around a reservation price built from those signals
         and a nonlinear inventory skew. Take liquidity only when the edge
         clearly exceeds the spread.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        try:
            self.dec = max(0, int(round(-math.log10(self.tick)))) + 1
        except Exception:
            self.dec = 3

        self.prev_trades = []
        self.prev_mid = None
        self.cov_fd = 0.0
        self.var_f = 1e-6
        self.lam = 0.0
        self.vol = self.tick
        self.resid_ewm = 0.0
        self.flow_ewm = 0.0
        self.n = 0

    # ---------------------------------------------------------------- helpers
    def rp(self, x):
        return round(round(x / self.tick) * self.tick, self.dec)

    def floor_p(self, x):
        return round(math.floor(x / self.tick + 1e-9) * self.tick, self.dec)

    def ceil_p(self, x):
        return round(math.ceil(x / self.tick - 1e-9) * self.tick, self.dec)

    @staticmethod
    def ok(x):
        try:
            return x is not None and math.isfinite(float(x)) and float(x) > 0
        except Exception:
            return False

    def new_trades(self, cur):
        prev = self.prev_trades
        if not prev:
            return cur
        m = min(len(prev), len(cur))
        for k in range(m, 0, -1):
            if prev[-k:] == cur[:k]:
                return cur[k:]
        return cur

    # ------------------------------------------------------------------- main
    def on_tick(self, obs: dict) -> list:
        try:
            return self.logic(obs)
        except Exception:
            return []

    def logic(self, obs):
        tick = self.tick
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self.ok(mid):
            if self.ok(bb) and self.ok(ba):
                mid = 0.5 * (float(bb) + float(ba))
            else:
                return []
        mid = float(mid)
        bb = float(bb) if self.ok(bb) else mid - tick
        ba = float(ba) if self.ok(ba) else mid + tick
        if ba <= bb:
            ba = bb + tick
        spread = max(ba - bb, tick)
        pos = int(obs.get("position", 0) or 0)

        # ------------------------------------------------ flow since last step
        tp = list(obs.get("trade_prices") or [])
        tv = list(obs.get("trade_volumes") or [])
        L = min(len(tp), len(tv))
        cur = [(float(tp[i]), float(tv[i])) for i in range(L)]
        if self.prev_mid is None:
            fresh = []
        else:
            fresh = self.new_trades(cur)
        self.prev_trades = cur
        flow = 0.0
        for _, v in fresh:
            if math.isfinite(v):
                flow += v

        # ------------------------------------------- impact & residual updates
        if self.prev_mid is not None:
            dmid = mid - self.prev_mid
            a = 0.97
            self.cov_fd = a * self.cov_fd + (1 - a) * flow * dmid
            self.var_f = a * self.var_f + (1 - a) * flow * flow
            lam = self.cov_fd / (self.var_f + 1e-9)
            self.lam = min(max(lam, 0.0), 0.5)
            resid = dmid - self.lam * flow
            self.vol = 0.95 * self.vol + 0.05 * max(abs(dmid), 0.25 * tick)
            self.resid_ewm = 0.85 * self.resid_ewm + 0.15 * resid
            self.flow_ewm = 0.9 * self.flow_ewm + 0.1 * flow
        self.prev_mid = mid
        self.n += 1
        vol = max(self.vol, 0.5 * tick)

        resid_z = max(-3.0, min(3.0, self.resid_ewm / vol))

        # -------------------------------------------------------- book shape
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        scale = max(spread, 2 * tick)
        B = A = 0.0
        bspan = aspan = 0.0
        for lvl in bids[:5]:
            try:
                p, q = float(lvl[0]), float(lvl[1])
            except Exception:
                continue
            d = max(mid - p, 0.0)
            B += q * math.exp(-d / scale)
            bspan = max(bspan, d)
        for lvl in asks[:5]:
            try:
                p, q = float(lvl[0]), float(lvl[1])
            except Exception:
                continue
            d = max(p - mid, 0.0)
            A += q * math.exp(-d / scale)
            aspan = max(aspan, d)
        tilt = (B - A) / (B + A) if (B + A) > 0 else 0.0
        vac = (aspan - bspan) / (aspan + bspan) if (aspan + bspan) > 0 else 0.0

        # ------------------------------------------------------ fair value
        warm = min(1.0, self.n / 30.0)
        alpha = warm * (0.6 * resid_z * vol) + 0.5 * spread * (0.6 * tilt + 0.3 * vac)

        x = pos / float(self.max_pos)
        risk_unit = max(spread, 2.0 * vol)
        inv_skew = -risk_unit * (1.2 * x + 1.5 * x ** 3)

        r = mid + alpha + inv_skew
        h = max(tick, 0.4 * spread, 1.0 * vol)

        orders = []
        buy_cap = self.max_pos - pos
        sell_cap = self.max_pos + pos

        # ------------------------------------------------ opportunistic takes
        take_th = 0.5 * spread + 1.5 * vol
        if r - ba > take_th and pos < 0.6 * self.max_pos and buy_cap > 0:
            q = min(self.max_q, 4, buy_cap)
            orders.append({"side": "buy", "type": "market", "qty": int(q)})
            buy_cap -= q
        elif bb - r > take_th and pos > -0.6 * self.max_pos and sell_cap > 0:
            q = min(self.max_q, 4, sell_cap)
            orders.append({"side": "sell", "type": "market", "qty": int(q)})
            sell_cap -= q

        # ---------------------------------- emergency de-risk when signal agrees
        if pos > 0.9 * self.max_pos and alpha <= 0 and sell_cap > 0:
            q = min(self.max_q, pos - int(0.7 * self.max_pos))
            if q > 0:
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                sell_cap -= q
        elif pos < -0.9 * self.max_pos and alpha >= 0 and buy_cap > 0:
            q = min(self.max_q, -pos - int(0.7 * self.max_pos))
            if q > 0:
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
                buy_cap -= q

        # ------------------------------------------------------ passive layers
        bid1 = self.floor_p(r - h)
        ask1 = self.ceil_p(r + h)
        bid1 = min(bid1, self.rp(ba - tick))
        ask1 = max(ask1, self.rp(bb + tick))
        if ask1 <= bid1:
            ask1 = self.rp(bid1 + tick)
        step2 = max(2 * tick, self.rp(h))
        bid2 = self.rp(bid1 - step2)
        ask2 = self.rp(ask1 + step2)

        buy_f = max(0.0, 1.0 - max(x, 0.0) * 1.1)
        sell_f = max(0.0, 1.0 + min(x, 0.0) * 1.1)

        def add(side, price, qty, cap):
            qty = int(min(qty, self.max_q, cap))
            if qty <= 0 or price <= 0 or len(orders) >= self.max_orders:
                return 0
            orders.append({"side": side, "type": "limit", "price": float(price), "qty": qty})
            return qty

        qb1 = int(round(6 * buy_f))
        qs1 = int(round(6 * sell_f))
        qb2 = int(round(8 * buy_f))
        qs2 = int(round(8 * sell_f))

        buy_cap -= add("buy", bid1, qb1, buy_cap)
        sell_cap -= add("sell", ask1, qs1, sell_cap)
        if bid2 > 0:
            buy_cap -= add("buy", bid2, qb2, buy_cap)
        sell_cap -= add("sell", ask2, qs2, sell_cap)

        return orders
