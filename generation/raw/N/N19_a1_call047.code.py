import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = max(1, int(params.get("max_order_qty", 10)))
        self.max_orders = max(1, int(params.get("max_orders_per_tick", 10)))
        try:
            self.dec = max(0, int(round(-math.log10(self.tick)))) + 2
        except Exception:
            self.dec = 4

        # Online RLS alpha model
        self.H = 5
        self.nf = 6
        self.lam = 0.998
        self.w = np.zeros(self.nf)
        self.P = np.eye(self.nf) * 1.0
        self.n_upd = 0
        self.pending = []
        self.mse_pred = 1.0
        self.mse_zero = 1.0

        # State
        self.mids = []
        self.var = 1.0
        self.last_mid = None
        self.last_equity = None
        self.ewma_d = 0.0
        self.ewma_abs = 1e-9
        self.spread_mult = 1.0

    # ---------- helpers ----------
    def _rnd(self, p):
        return round(p, self.dec)

    def _floor_tick(self, p):
        return self._rnd(math.floor(p / self.tick + 1e-9) * self.tick)

    def _ceil_tick(self, p):
        return self._rnd(math.ceil(p / self.tick - 1e-9) * self.tick)

    @staticmethod
    def _clip(x, lo, hi):
        return lo if x < lo else (hi if x > hi else x)

    def _features(self, obs, mid, vol):
        tick = self.tick
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq1 = float(bids[0][1]) if bids else 0.0
        aq1 = float(asks[0][1]) if asks else 0.0
        s1 = bq1 + aq1
        imb1 = (bq1 - aq1) / s1 if s1 > 0 else 0.0

        bd = sum(float(q) for _, q in bids[:5]) if bids else 0.0
        ad = sum(float(q) for _, q in asks[:5]) if asks else 0.0
        s5 = bd + ad
        imb5 = (bd - ad) / s5 if s5 > 0 else 0.0

        dm = 0.0
        if bids and asks and s1 > 0:
            bb = float(bids[0][0])
            ba = float(asks[0][0])
            micro = (bb * aq1 + ba * bq1) / s1
            dm = self._clip((micro - mid) / tick, -5.0, 5.0)

        tv = obs.get("trade_volumes") or []
        tv = list(tv)[-10:]
        flow = 0.0
        if tv:
            num = 0.0
            den = 0.0
            for i, v in enumerate(tv):
                wt = i + 1.0
                v = float(v)
                num += wt * v
                den += wt * abs(v)
            if den > 0:
                flow = num / den

        r = 0.0
        if len(self.mids) > self.H:
            ret = (mid - self.mids[-self.H - 1]) / tick
            r = self._clip(ret / (vol * math.sqrt(self.H) + 1e-9), -4.0, 4.0)

        return np.array([1.0, imb1, imb5, dm, flow, r])

    def _rls_update(self, x, y):
        Px = self.P.dot(x)
        denom = self.lam + float(x.dot(Px))
        if denom <= 1e-12 or not math.isfinite(denom):
            return
        k = Px / denom
        err = y - float(self.w.dot(x))
        self.w = self.w + k * err
        self.P = (self.P - np.outer(k, Px)) / self.lam
        if (not np.all(np.isfinite(self.P))) or np.trace(self.P) > 1e4 \
                or not np.all(np.isfinite(self.w)):
            self.P = np.eye(self.nf) * 1.0
            if not np.all(np.isfinite(self.w)):
                self.w = np.zeros(self.nf)
        self.n_upd += 1

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        tick = self.tick
        mid = float(obs.get("mid", float("nan")))
        best_bid = float(obs.get("best_bid", float("nan")))
        best_ask = float(obs.get("best_ask", float("nan")))
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        step = int(obs.get("step", 0))

        if not math.isfinite(mid) or mid <= 0:
            return []
        if not math.isfinite(best_bid) or best_bid <= 0:
            best_bid = mid - tick
        if not math.isfinite(best_ask) or best_ask <= 0:
            best_ask = mid + tick
        if best_ask <= best_bid:
            best_bid = self._floor_tick(mid - tick / 2.0)
            best_ask = best_bid + tick
        spread_ticks = max(1.0, (best_ask - best_bid) / tick)

        # Volatility (ticks per step)
        if self.last_mid is not None:
            d = (mid - self.last_mid) / tick
            d = self._clip(d, -50.0, 50.0)
            self.var = 0.97 * self.var + 0.03 * d * d
        self.last_mid = mid
        vol = max(0.3, math.sqrt(max(self.var, 1e-9)))

        # PnL-based spread adaptation (adverse selection guard)
        equity = cash + pos * mid
        if self.last_equity is not None:
            dE = equity - self.last_equity
            if math.isfinite(dE):
                self.ewma_d = 0.99 * self.ewma_d + 0.01 * dE
                self.ewma_abs = 0.99 * self.ewma_abs + 0.01 * abs(dE)
        self.last_equity = equity
        if step > 200 and self.ewma_abs > 1e-9:
            ratio = self.ewma_d / self.ewma_abs
            if ratio < -0.02:
                self.spread_mult *= 1.003
            elif ratio > 0.02:
                self.spread_mult *= 0.999
            self.spread_mult = self._clip(self.spread_mult, 0.7, 3.0)

        # Features & learning
        x = self._features(obs, mid, vol)
        ycap = 6.0 * vol * math.sqrt(self.H) + 2.0
        while len(self.pending) >= self.H:
            x0, p0, m0 = self.pending.pop(0)
            y = self._clip((mid - m0) / tick, -ycap, ycap)
            self.mse_pred = 0.995 * self.mse_pred + 0.005 * (y - p0) ** 2
            self.mse_zero = 0.995 * self.mse_zero + 0.005 * y * y
            self._rls_update(x0, y)

        pcap = 3.0 * vol * math.sqrt(self.H) + 1.0
        pred = self._clip(float(self.w.dot(x)), -pcap, pcap)
        if not math.isfinite(pred):
            pred = 0.0
        self.pending.append((x, pred, mid))

        self.mids.append(mid)
        if len(self.mids) > 300:
            self.mids = self.mids[-300:]

        wgt = 0.0
        if self.n_upd >= 150 and self.mse_zero > 1e-9:
            skill = 1.0 - self.mse_pred / self.mse_zero
            wgt = self._clip(skill / 0.1, 0.0, 1.0)
        alpha = wgt * pred  # expected move in ticks

        # Quoting parameters
        inv = pos / float(self.max_pos) if self.max_pos > 0 else 0.0
        h = self.spread_mult * max(1.0, 0.35 * spread_ticks, 0.8 * vol)
        k_inv = max(2.0, 2.5 * h)
        skew = -inv * k_inv
        fair = mid + (alpha + skew) * tick

        buy_room = max(0, self.max_pos - pos)
        sell_room = max(0, self.max_pos + pos)
        orders = []

        # Aggressive taking on strong signal
        edge_buy = alpha - spread_ticks / 2.0
        edge_sell = -alpha - spread_ticks / 2.0
        take_thr = 1.0 + 0.3 * vol
        if edge_buy > take_thr and buy_room > 0 and inv < 0.6:
            q = int(min(self.max_qty, buy_room,
                        max(1, round(self.max_qty * min(1.0, edge_buy / (3.0 * take_thr))))))
            if q > 0:
                orders.append({"side": "buy", "type": "market", "qty": q})
                buy_room -= q
        elif edge_sell > take_thr and sell_room > 0 and inv > -0.6:
            q = int(min(self.max_qty, sell_room,
                        max(1, round(self.max_qty * min(1.0, edge_sell / (3.0 * take_thr))))))
            if q > 0:
                orders.append({"side": "sell", "type": "market", "qty": q})
                sell_room -= q

        # Emergency unwind if near limit and signal is against us
        if not orders:
            if inv > 0.85 and alpha < -0.5 and sell_room > 0:
                q = int(min(max(1, self.max_qty // 2), sell_room, pos))
                if q > 0:
                    orders.append({"side": "sell", "type": "market", "qty": q})
                    sell_room -= q
            elif inv < -0.85 and alpha > 0.5 and buy_room > 0:
                q = int(min(max(1, self.max_qty // 2), buy_room, -pos))
                if q > 0:
                    orders.append({"side": "buy", "type": "market", "qty": q})
                    buy_room -= q

        # Passive quotes
        bid_px = self._floor_tick(fair - h * tick)
        bid_px = min(bid_px, self._rnd(best_ask - tick))
        ask_px = self._ceil_tick(fair + h * tick)
        ask_px = max(ask_px, self._rnd(best_bid + tick))
        if bid_px >= ask_px:
            bid_px = self._rnd(ask_px - tick)

        spacing = max(1, int(round(0.7 * h))) * tick
        n_levels = 3
        slots = self.max_orders - len(orders)
        per_side = max(0, min(n_levels, slots // 2))

        frac_b = self._clip(1.0 - inv, 0.1, 1.0) if inv > 0 else 1.0
        frac_a = self._clip(1.0 + inv, 0.1, 1.0) if inv < 0 else 1.0

        for i in range(per_side):
            if buy_room <= 0:
                break
            px = self._rnd(bid_px - i * spacing)
            if px <= 0:
                break
            q = int(round(self.max_qty * frac_b)) if i == 0 else self.max_qty
            q = int(min(max(1, q), buy_room, self.max_qty))
            if q > 0:
                orders.append({"side": "buy", "type": "limit", "price": px, "qty": q})
                buy_room -= q

        for i in range(per_side):
            if sell_room <= 0:
                break
            px = self._rnd(ask_px + i * spacing)
            q = int(round(self.max_qty * frac_a)) if i == 0 else self.max_qty
            q = int(min(max(1, q), sell_room, self.max_qty))
            if q > 0:
                orders.append({"side": "sell", "type": "limit", "price": px, "qty": q})
                sell_room -= q

        return orders[: self.max_orders]
