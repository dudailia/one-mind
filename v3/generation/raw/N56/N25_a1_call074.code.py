import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with an online-learned short-horizon signal,
    adaptive quote width based on realized fill quality, and stress controls."""

    H = 5          # forecast horizon in steps
    MARK = 8       # fill mark-out horizon in steps
    NF = 4         # number of features

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.soft_pos = max(1, int(0.7 * self.max_pos))

        self.n = 0
        self.mids = []
        self.feats = []
        self.preds = []
        self.ema_fast = None
        self.ema_slow = None
        self.var_fast = None
        self.var_slow = None
        self.avg_spread = None

        self.A = np.eye(self.NF) * 25.0
        self.b = np.zeros(self.NF)
        self.ridge = np.eye(self.NF) * 25.0
        self.skill_xy = 0.0
        self.skill_xx = 5.0

        self.last_pos = None
        self.last_cash = None
        self.took = False
        self.pending = []
        self.edge = 0.0
        self.extra = 0.0
        self.stress_left = 0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            return []

    @staticmethod
    def _valid(x):
        return x is not None and math.isfinite(x) and x > 0

    def _features(self, obs, mid, sigma):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = sum(float(l[1]) / (i + 1) for i, l in enumerate(bids[:3]))
        aq = sum(float(l[1]) / (i + 1) for i, l in enumerate(asks[:3]))
        imb = (bq - aq) / (bq + aq) if bq + aq > 0 else 0.0

        vols = list(obs.get("trade_volumes") or [])[-20:]
        gross = sum(abs(v) for v in vols)
        flow = float(sum(vols)) / gross if gross > 0 else 0.0

        dev_fast = (mid - self.ema_fast) / (2.0 * sigma)
        dev_slow = (mid - self.ema_slow) / (6.0 * sigma)
        return np.array([
            imb,
            flow,
            max(-2.0, min(2.0, dev_fast)),
            max(-2.0, min(2.0, dev_slow)),
        ], dtype=float)

    def _update_fills(self, pos, cash, mid):
        if self.last_pos is not None:
            dq = pos - self.last_pos
            dc = cash - self.last_cash
            if (dq != 0 or abs(dc) > 1e-9) and not self.took:
                self.pending.append((self.n, dq, dc))
        self.last_pos = pos
        self.last_cash = cash

        while self.pending and self.n - self.pending[0][0] >= self.MARK:
            _, dq, dc = self.pending.pop(0)
            shares = max(abs(dq), self.max_qty)
            pnl = (dc + dq * mid) / shares / self.tick
            pnl = max(-20.0, min(20.0, pnl))
            self.edge += 0.05 * (pnl - self.edge)
            if self.edge < 0.0:
                self.extra = min(5.0, self.extra + 0.10)
            elif self.edge > 0.4:
                self.extra = max(0.0, self.extra - 0.05)
        self.extra *= 0.9995

    def _decide(self, obs):
        tick = self.tick
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._valid(bb) or not self._valid(ba) or ba <= bb:
            return []
        bb, ba = float(bb), float(ba)
        mid = 0.5 * (bb + ba)
        spread = ba - bb
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))

        # ---- state updates ----
        self.n += 1
        if self.ema_fast is None:
            self.ema_fast = self.ema_slow = mid
            self.var_fast = self.var_slow = tick * tick
            self.avg_spread = spread
        else:
            d2 = (mid - self.mids[-1]) ** 2
            self.var_fast += 0.10 * (d2 - self.var_fast)
            # Cap shocks so the baseline volatility stays a baseline
            self.var_slow += 0.01 * (min(d2, 16.0 * self.var_slow) - self.var_slow)
            self.var_slow = max(self.var_slow, (0.25 * tick) ** 2)
            self.ema_fast += 0.20 * (mid - self.ema_fast)
            self.ema_slow += 0.03 * (mid - self.ema_slow)
            self.avg_spread += 0.02 * (min(spread, 4 * self.avg_spread) - self.avg_spread)

        sig_f = math.sqrt(max(self.var_fast, (0.25 * tick) ** 2))
        sig_s = math.sqrt(self.var_slow)
        sigma = max(sig_f, 0.7 * sig_s)
        self.mids.append(mid)
        self._update_fills(pos, cash, mid)

        # ---- online forecast, in ticks over H steps ----
        x = self._features(obs, mid, max(sig_s, 0.5 * tick))
        if len(self.feats) >= self.H:
            x_old = self.feats[-self.H]
            p_old = self.preds[-self.H]
            y = (mid - self.mids[-1 - self.H]) / tick
            lim = 8.0 * max(1.0, sig_s / tick)
            y = max(-lim, min(lim, y))
            lam = 0.998
            self.A = lam * self.A + (1 - lam) * self.ridge + np.outer(x_old, x_old)
            self.b = lam * self.b + x_old * y
            self.skill_xy = lam * self.skill_xy + p_old * y
            self.skill_xx = lam * self.skill_xx + p_old * p_old

        raw = float(np.dot(np.linalg.solve(self.A, self.b), x))
        if not math.isfinite(raw):
            raw = 0.0
        self.feats.append(x)
        self.preds.append(raw)
        if len(self.mids) > 200:
            self.mids = self.mids[-60:]
            self.feats = self.feats[-60:]
            self.preds = self.preds[-60:]

        # Shrink the forecast by its measured out-of-sample skill
        skill = max(0.0, min(1.0, self.skill_xy / (self.skill_xx + 5.0)))
        cap = 3.0 * max(tick, sigma)
        alpha = max(-cap, min(cap, raw * skill * tick))

        # ---- stress detection ----
        k = min(10, len(self.mids) - 1)
        move = mid - self.mids[-1 - k] if k > 0 else 0.0
        shock = max(5.0 * sig_s * math.sqrt(max(k, 1)), 6.0 * tick)
        if self.n > 30 and (abs(move) > shock or sig_f > 3.5 * sig_s
                            or spread > 4.0 * self.avg_spread + tick):
            self.stress_left = 10
        elif self.stress_left > 0:
            self.stress_left -= 1
        stress = self.stress_left > 0

        orders = []
        self.took = False
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bid_sz = int(bids[0][1]) if bids else self.max_qty
        ask_sz = int(asks[0][1]) if asks else self.max_qty

        buy_cap = max(0, self.soft_pos - pos)
        sell_cap = max(0, self.soft_pos + pos)

        # ---- aggressive orders: strong forecast or stress de-risking ----
        hurdle = 0.5 * spread + tick + 0.25 * sigma
        take_lim = self.max_pos // 2
        want = 0
        if self.n > 300 and not stress:
            if alpha > hurdle and pos < take_lim:
                want = min(self.max_qty, ask_sz, take_lim - pos)
            elif alpha < -hurdle and pos > -take_lim:
                want = -min(self.max_qty, bid_sz, take_lim + pos)
        if stress and abs(pos) > 0.5 * self.max_pos and pos * move < 0:
            if pos > 0:
                want = -min(self.max_qty, bid_sz)
            else:
                want = min(self.max_qty, ask_sz)

        if want > 0:
            orders.append(self._limit("buy", ba, want))
            buy_cap = max(0, buy_cap - want)
            sell_cap = 0
            self.took = True
        elif want < 0:
            orders.append(self._limit("sell", bb, -want))
            sell_cap = max(0, sell_cap + want)
            buy_cap = 0
            self.took = True

        # ---- passive quotes ----
        half = max(0.5 * tick, 0.4 * sigma) + self.extra * tick
        if stress:
            half = 2.0 * half + 0.5 * sigma + tick
        inv = pos / float(self.max_pos)
        skew = inv * (1.5 * tick + 1.5 * sigma + 0.5 * min(spread, 4 * tick))
        res = mid + alpha - skew

        bid_t = int(math.floor((res - half) / tick + 0.3))
        ask_t = int(math.ceil((res + half) / tick - 0.3))
        bb_t = int(round(bb / tick))
        ba_t = int(round(ba / tick))
        improve = 1 if ba_t - bb_t >= 3 else 0

        # Never pay more than needed for priority, and never cross the book
        bid_t = min(bid_t, bb_t + improve, ba_t - 1)
        ask_t = max(ask_t, ba_t - improve, bb_t + 1)

        # Work large inventory out at the touch
        if pos > 0.4 * self.max_pos:
            ask_t = min(ask_t, ba_t)
        elif pos < -0.4 * self.max_pos:
            bid_t = max(bid_t, bb_t)
        if bid_t >= ask_t:
            if pos > 0:
                bid_t = ask_t - 1
            else:
                ask_t = bid_t + 1

        size = self.max_qty
        levels = 3
        if self.n <= 20 or stress:
            size = max(1, self.max_qty // 2)
            levels = 2
        if stress:
            # Do not add inventory against a violent move
            if move < 0:
                buy_cap = min(buy_cap, max(0, -pos))
            elif move > 0:
                sell_cap = min(sell_cap, max(0, pos))

        gap = max(1, int(round(0.5 * sigma / tick)))
        for i in range(levels):
            q = min(size, buy_cap)
            p = bid_t - i * gap
            if q > 0 and p > 0 and len(orders) < self.max_orders:
                orders.append(self._limit("buy", p * tick, q))
                buy_cap -= q
            q = min(size, sell_cap)
            p = ask_t + i * gap
            if q > 0 and len(orders) < self.max_orders:
                orders.append(self._limit("sell", p * tick, q))
                sell_cap -= q

        return orders[:self.max_orders]

    def _limit(self, side, price, qty):
        return {
            "side": side,
            "type": "limit",
            "price": round(float(price), 2),
            "qty": int(qty),
        }
