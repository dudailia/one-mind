import math
import numpy as np


class Strategy:
    """Adaptive market maker: online short-horizon forecast, inventory skew,
    markout-based widening and a one-sided-move (flash crash) guard."""

    H = 5            # forecast horizon in steps
    MARK_H = 10      # markout horizon for own fills
    NF = 6           # number of features

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.soft_pos = max(1, int(0.6 * self.max_pos))

        self.mids = []
        self.feats = []
        self.scales = []
        self.w = np.zeros(self.NF)
        self.P = np.eye(self.NF) / 50.0
        self.n_fit = 0
        self.err_var = 1.0
        self.raw_var = 1.0

        self.fast_var = None
        self.slow_var = None

        self.last_pos = 0
        self.last_cash = None
        self.fills = []
        self.markout = 0.0
        self.extra = 0.0

        self.crash_dir = 0
        self.cooldown = 0
        self.t = 0

    # ---------- helpers ----------
    def _valid(self, x):
        return x is not None and math.isfinite(x) and x > 0

    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-6) * self.tick, 6)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-6) * self.tick, 6)

    def _ret(self, k):
        if len(self.mids) <= k:
            return 0.0
        return self.mids[-1] - self.mids[-1 - k]

    def _update_vol(self, spread):
        if self.fast_var is None:
            v0 = max(0.5 * self.tick, 0.25 * spread) ** 2
            self.fast_var = v0
            self.slow_var = v0
            return
        d = self._ret(1)
        self.fast_var += 0.08 * (d * d - self.fast_var)
        a = max(0.01, 1.0 / (self.t + 5.0))
        self.slow_var += a * (min(d * d, 16.0 * self.slow_var) - self.slow_var)
        floor = (0.2 * self.tick) ** 2
        self.fast_var = max(self.fast_var, floor)
        self.slow_var = max(self.slow_var, floor)

    def _update_fills(self, mid, pos, cash):
        if self.last_cash is not None:
            dq = pos - self.last_pos
            if dq != 0:
                px = -(cash - self.last_cash) / dq
                if math.isfinite(px) and abs(px - mid) < 0.2 * mid:
                    self.fills.append((self.t, dq, px))
        self.last_pos = pos
        self.last_cash = cash

        while self.fills and self.t - self.fills[0][0] >= self.MARK_H:
            _, dq, px = self.fills.pop(0)
            pnl = (mid - px) if dq > 0 else (px - mid)
            weight = 0.04 * min(1.0, abs(dq) / 10.0)
            self.markout += weight * (pnl - self.markout)

        target = max(0.0, -self.markout)
        cap = max(3.0 * self.tick, 2.0 * math.sqrt(self.slow_var))
        self.extra += 0.05 * (min(target, cap) - self.extra)
        self.markout *= 0.9995

    def _features(self, obs, mid, bb, ba, vol):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        q_b = float(bids[0][1]) if bids else 0.0
        q_a = float(asks[0][1]) if asks else 0.0
        top = (q_b - q_a) / (q_b + q_a) if q_b + q_a > 0 else 0.0
        d_b = float(sum(l[1] for l in bids[:5]))
        d_a = float(sum(l[1] for l in asks[:5]))
        deep = (d_b - d_a) / (d_b + d_a) if d_b + d_a > 0 else 0.0

        vols = obs.get("trade_volumes") or []
        flow = 0.0
        if len(vols) > 0:
            v = np.asarray(vols, dtype=float)
            decay = 0.9 ** np.arange(len(v) - 1, -1, -1)
            den = float(np.sum(np.abs(v) * decay))
            if den > 0:
                flow = float(np.sum(v * decay)) / den

        r1 = self._ret(1) / vol
        r5 = self._ret(5) / (vol * math.sqrt(5.0))
        r20 = self._ret(20) / (vol * math.sqrt(20.0))
        x = np.array([top, deep, flow, r1, r5, r20], dtype=float)
        x = np.nan_to_num(x, nan=0.0, posinf=0.0, neginf=0.0)
        return np.clip(x, -4.0, 4.0)

    def _learn(self, mid):
        # Features stored H steps ago are matched with the realised move.
        if len(self.feats) < self.H:
            return
        x = self.feats[-self.H]
        scale = self.scales[-self.H]
        y = (mid - self.mids[-1 - self.H]) / scale
        y = max(-6.0, min(6.0, y))
        pred = float(self.w @ x)
        err = y - pred
        self.err_var += 0.01 * (err * err - self.err_var)
        self.raw_var += 0.01 * (y * y - self.raw_var)
        lam = 0.999
        Px = self.P @ x
        k = Px / (lam + float(x @ Px))
        self.w = self.w + k * err
        self.P = (self.P - np.outer(k, Px)) / lam
        self.P = 0.5 * (self.P + self.P.T)
        if float(np.trace(self.P)) > 10.0 or not np.all(np.isfinite(self.w)):
            self.P = np.eye(self.NF) / 50.0
            if not np.all(np.isfinite(self.w)):
                self.w = np.zeros(self.NF)
        self.n_fit += 1

    def _update_crash(self):
        k = min(8, len(self.mids) - 1)
        if k >= 2 and self.t > 20:
            z = self._ret(k) / (math.sqrt(self.slow_var) * math.sqrt(k))
            if abs(z) > 4.0 and abs(self._ret(k)) > 3.0 * self.tick:
                self.crash_dir = 1 if z > 0 else -1
                self.cooldown = 10
                return
        if self.cooldown > 0:
            self.cooldown -= 1
            if self.cooldown == 0:
                self.crash_dir = 0

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list[dict]:
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not (self._valid(mid) and self._valid(bb) and self._valid(ba)):
            return []
        if ba <= bb:
            return []

        tick = self.tick
        mid = float(mid)
        bb = float(bb)
        ba = float(ba)
        spread = ba - bb
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))

        self.t += 1
        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-100:]

        self._update_vol(spread)
        self._update_fills(mid, pos, cash)
        if len(self.mids) > self.H:
            self._learn(mid)
        self._update_crash()

        vol = math.sqrt(self.fast_var)
        slow = math.sqrt(self.slow_var)
        x = self._features(obs, mid, bb, ba, vol)
        self.feats.append(x)
        self.scales.append(vol)
        if len(self.feats) > 50:
            self.feats = self.feats[-20:]
            self.scales = self.scales[-20:]

        # Forecast of the mid H steps ahead, trusted gradually.
        trust = min(1.0, self.n_fit / 200.0)
        pred = trust * float(self.w @ x) * vol
        lim = 3.0 * vol
        pred = max(-lim, min(lim, pred))
        skill = 1.0 - self.err_var / max(self.raw_var, 1e-9)

        # Inventory-adjusted reservation price.
        inv = pos / float(self.soft_pos)
        skew = max(1.5 * tick, 0.5 * spread, 1.2 * vol)
        res = mid + pred - inv * skew

        edge = max(0.25 * tick, 0.15 * vol) + self.extra
        if vol > 2.0 * slow:
            edge += 0.5 * (vol - 2.0 * slow)
        buy_edge = 0.0 if pos < 0 else edge
        sell_edge = 0.0 if pos > 0 else edge

        orders = []
        buy_room = max(0, self.max_pos - pos)
        sell_room = max(0, self.max_pos + pos)
        allow_buy = True
        allow_sell = True

        # Leave inventory that is on the wrong side of a violent move.
        if self.crash_dir < 0:
            allow_buy = pos < 0
            if pos > 15:
                q = min(self.max_qty, pos - 10)
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                sell_room -= q
        elif self.crash_dir > 0:
            allow_sell = pos > 0
            if pos < -15:
                q = min(self.max_qty, -pos - 10)
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
                buy_room -= q

        # Take liquidity only when the forecast clearly pays for the spread.
        if not orders and self.n_fit > 300 and skill > 0.03:
            need = 0.5 * spread + max(0.5 * tick, 0.3 * vol) + self.extra
            signal = pred - inv * 0.5 * skew
            if signal > need and pos < self.soft_pos and self.crash_dir >= 0:
                q = min(self.max_qty, self.soft_pos - pos, buy_room)
                if q > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
                    buy_room -= q
                    allow_sell = False
            elif signal < -need and pos > -self.soft_pos and self.crash_dir <= 0:
                q = min(self.max_qty, self.soft_pos + pos, sell_room)
                if q > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                    sell_room -= q
                    allow_buy = False

        # Passive quotes: improve by one tick when the spread is wide.
        improve = tick if spread > 2.5 * tick else 0.0
        bid = min(self._floor(res - buy_edge), self._floor(bb + improve))
        ask = max(self._ceil(res + sell_edge), self._ceil(ba - improve))
        bid = min(bid, self._floor(ba - tick))
        ask = max(ask, self._ceil(bb + tick))

        gap = max(1, int(round(0.6 * vol / tick))) * tick
        levels = 3

        if allow_buy:
            if pos < 0 and self.crash_dir < 0:
                room = min(buy_room, -pos)
            else:
                room = min(buy_room, self.soft_pos - pos)
            for i in range(levels):
                if room <= 0 or len(orders) >= self.max_orders:
                    break
                p = self._floor(bid - i * gap)
                if p <= 0:
                    break
                q = min(self.max_qty, room)
                orders.append({"side": "buy", "type": "limit",
                               "price": round(p, 2), "qty": int(q)})
                room -= q

        if allow_sell:
            if pos > 0 and self.crash_dir > 0:
                room = min(sell_room, pos)
            else:
                room = min(sell_room, self.soft_pos + pos)
            for i in range(levels):
                if room <= 0 or len(orders) >= self.max_orders:
                    break
                p = self._ceil(ask + i * gap)
                q = min(self.max_qty, room)
                orders.append({"side": "sell", "type": "limit",
                               "price": round(p, 2), "qty": int(q)})
                room -= q

        return orders[: self.max_orders]
