import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with an online-learned short-horizon signal,
    adaptive quote width based on fill markouts, and flash-move protection."""

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.soft_pos = int(0.7 * self.max_pos)
        self.mids = []

        # Volatility estimates (per-step variance)
        self.var_fast = None
        self.var_base = None
        self.slow_ema = None

        # Online ridge regression
        self.h = 5
        self.nf = 6
        self.xtx = np.zeros((self.nf, self.nf))
        self.xty = np.zeros(self.nf)
        self.n_obs = 0
        self.feat_hist = []
        self.pred_hist = []
        self.skill_cov = 0.0
        self.skill_var = 1.0

        # Fill markouts
        self.last_pos = 0
        self.last_cash = None
        self.fills = []
        self.extra_edge = 0.0

        # Flash event state
        self.event_dir = 0
        self.event_anchor = 0.0
        self.event_extreme = 0.0
        self.event_age = 0
        self.since_extreme = 0

    # ---------- helpers ----------
    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-6) * self.tick, 6)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-6) * self.tick, 6)

    def _update_vol(self, mid):
        if self.slow_ema is None:
            self.slow_ema = mid
            self.var_fast = (0.5 * self.tick) ** 2
            self.var_base = (0.5 * self.tick) ** 2
            return
        self.slow_ema += 0.02 * (mid - self.slow_ema)
        d2 = (mid - self.mids[-2]) ** 2
        self.var_fast += 0.1 * (d2 - self.var_fast)
        n = len(self.mids)
        if n < 40:
            self.var_base += (d2 - self.var_base) / (n + 1.0)
        else:
            capped = min(d2, 9.0 * self.var_base)
            self.var_base += 0.01 * (capped - self.var_base)
        self.var_base = max(self.var_base, (0.2 * self.tick) ** 2)

    def _features(self, obs, mid, sigma):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        b1 = float(bids[0][1]) if bids else 0.0
        a1 = float(asks[0][1]) if asks else 0.0
        imb1 = (b1 - a1) / (b1 + a1) if (b1 + a1) > 0 else 0.0
        bd = float(sum(q for _, q in bids))
        ad = float(sum(q for _, q in asks))
        imbd = (bd - ad) / (bd + ad) if (bd + ad) > 0 else 0.0

        flow = 0.0
        vols = obs.get("trade_volumes") or []
        if len(vols) > 0:
            v = np.asarray(vols, dtype=float)
            w = 0.88 ** np.arange(len(v) - 1, -1, -1)
            den = float(np.sum(w * np.abs(v)))
            if den > 0:
                flow = float(np.sum(w * v)) / den

        m = self.mids
        r1 = (mid - m[-2]) / sigma if len(m) > 1 else 0.0
        r10 = (mid - m[-11]) / (sigma * math.sqrt(10)) if len(m) > 10 else 0.0
        dev = (mid - self.slow_ema) / (sigma * 5.0)
        x = np.array([imb1, imbd, flow, r1, r10, dev], dtype=float)
        return np.clip(x, -3.0, 3.0), imb1

    def _learn(self, mid, sigma):
        """Update the model with the sample whose target has just matured."""
        if len(self.feat_hist) < self.h:
            return
        x, m0 = self.feat_hist[-self.h]
        p0 = self.pred_hist[-self.h]
        y = max(-6.0, min(6.0, (mid - m0) / sigma))
        self.xtx = 0.999 * self.xtx + np.outer(x, x)
        self.xty = 0.999 * self.xty + x * y
        self.n_obs += 1
        if self.n_obs > 60:
            self.skill_cov = 0.99 * self.skill_cov + 0.01 * p0 * y
            self.skill_var = 0.99 * self.skill_var + 0.01 * p0 * p0
        if len(self.feat_hist) > 50:
            self.feat_hist = self.feat_hist[-20:]
            self.pred_hist = self.pred_hist[-20:]

    def _update_markouts(self, step, pos, cash, mid, spread):
        if self.last_cash is not None:
            dpos = pos - self.last_pos
            if dpos != 0:
                price = -(cash - self.last_cash) / dpos
                if abs(price - mid) < 5.0 * spread + 10.0 * self.tick:
                    side = 1 if dpos > 0 else -1
                    self.fills.append((step, side, price))
        self.last_pos = pos
        self.last_cash = cash

        self.extra_edge *= 0.998
        while self.fills and step - self.fills[0][0] >= self.h:
            _, side, price = self.fills.pop(0)
            markout = side * (mid - price)
            self.extra_edge -= 0.05 * markout
        cap = 1.5 * spread + 2.0 * self.tick
        self.extra_edge = max(0.0, min(cap, self.extra_edge))

    def _update_event(self, mid, spread, base):
        """Detect abnormal moves. Returns (momentum_dir, target_position)."""
        m = self.mids
        momentum = 0
        if len(m) < 45:
            return 0, 0

        r8 = mid - m[-9]
        r20 = mid - m[-21]
        z8 = r8 / (base * math.sqrt(8))
        z20 = r20 / (base * math.sqrt(20))
        big = 3.0 * spread + 2.0 * self.tick

        if abs(z8) > 4.0 and abs(r8) > big:
            momentum = 1 if r8 > 0 else -1

        if self.event_dir == 0:
            if abs(z20) > 5.0 and abs(r20) > big:
                self.event_dir = 1 if r20 > 0 else -1
                self.event_anchor = m[-21]
                self.event_extreme = mid
                self.event_age = 0
                self.since_extreme = 0
            return momentum, 0

        self.event_age += 1
        d = self.event_dir
        if d * (mid - self.event_extreme) > 0:
            self.event_extreme = mid
            self.since_extreme = 0
        else:
            self.since_extreme += 1

        size = abs(self.event_extreme - self.event_anchor)
        recovery = d * (self.event_extreme - mid) / max(size, self.tick)

        if recovery > 0.65 or self.since_extreme > 120 or self.event_age > 400:
            self.event_dir = 0
            return momentum, 0

        target = 0
        turning = d * (mid - m[-4]) <= 0
        if self.since_extreme >= 4 and recovery > 0.12 and turning:
            target = -d * int(0.5 * self.max_pos)
        elif self.since_extreme >= 4 and recovery > 0.12:
            target = -d * int(0.25 * self.max_pos)
        return momentum, target

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            return []

    def _decide(self, obs):
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if bb is None or ba is None:
            return []
        bb, ba = float(bb), float(ba)
        if not (math.isfinite(bb) and math.isfinite(ba)) or bb <= 0 or ba <= bb:
            return []

        tick = self.tick
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        mid = 0.5 * (bb + ba)
        spread = ba - bb

        self.mids.append(mid)
        if len(self.mids) > 600:
            self.mids = self.mids[-300:]
        self._update_vol(mid)
        base = math.sqrt(self.var_base)
        fast = math.sqrt(max(self.var_fast, 1e-12))

        self._update_markouts(step, pos, cash, mid, spread)

        # Signal
        self._learn(mid, base)
        x, imb1 = self._features(obs, mid, base)
        raw = 0.0
        if self.n_obs > 60:
            beta = np.linalg.solve(self.xtx + 30.0 * np.eye(self.nf), self.xty)
            raw = float(np.dot(beta, x))
            if not math.isfinite(raw):
                raw = 0.0
            raw = max(-3.0, min(3.0, raw))
        self.feat_hist.append((x, mid))
        self.pred_hist.append(raw)

        skill = 0.0
        if self.n_obs > 150:
            skill = self.skill_cov / (self.skill_var + 1e-3)
            skill = max(0.0, min(1.0, skill))
        prior = 0.2 * min(spread, 6.0 * tick) * imb1
        fair = mid + skill * raw * base + (1.0 - skill) * prior

        momentum, target = self._update_event(mid, spread, base)

        # Reservation price: shift against inventory
        inv = (pos - target) / float(self.max_pos)
        inv_coef = max(1.5 * tick, 0.6 * spread, 1.5 * base)
        res = fair - inv * inv_coef

        orders = []
        buy_room = max(0, min(self.max_pos, target + self.soft_pos) - pos)
        sell_room = max(0, pos - max(-self.max_pos, target - self.soft_pos))

        def add(side, price, qty):
            qty = int(min(qty, self.max_qty))
            if qty > 0 and price > 0 and len(orders) < self.max_orders:
                orders.append({"side": side, "type": "limit",
                               "price": round(price, 2), "qty": qty})
                return qty
            return 0

        # 1) Abnormal move against our inventory: reduce risk quickly
        if momentum != 0 and pos * momentum < 0:
            left = min(abs(pos), 3 * self.max_qty)
            side = "buy" if pos < 0 else "sell"
            price = ba + 2 * tick if pos < 0 else bb - 2 * tick
            while left > 0:
                q = add(side, price, left)
                if q == 0:
                    break
                left -= q
            return orders

        # 2) Move toward the reversion target after a flash move stabilises
        gap = target - pos
        if target != 0 and gap * target > 0 and abs(gap) >= 10:
            left = min(abs(gap), 2 * self.max_qty)
            side = "buy" if gap > 0 else "sell"
            price = ba if gap > 0 else bb
            while left > 0:
                q = add(side, price, left)
                if q == 0:
                    break
                left -= q
            return orders

        # 3) Take liquidity only when the validated signal pays for the spread
        take_margin = 0.5 * tick + 0.25 * base
        take_side = 0
        if skill > 0.3:
            if res > ba + take_margin and buy_room > 0 and momentum >= 0:
                take_side = 1
                buy_room -= add("buy", ba, buy_room)
            elif res < bb - take_margin and sell_room > 0 and momentum <= 0:
                take_side = -1
                sell_room -= add("sell", bb, sell_room)

        # 4) Passive quotes
        edge = max(0.4 * tick, 0.2 * spread, 0.2 * fast) + self.extra_edge
        # Inventory-reducing quotes need less edge
        buy_edge = edge * (0.5 if inv < -0.3 else 1.0)
        sell_edge = edge * (0.5 if inv > 0.3 else 1.0)

        improve = tick if spread > 2.5 * tick else 0.0
        top_buy = bb + improve
        top_sell = ba - improve
        if inv < -0.5 and spread > 1.5 * tick:
            top_buy = max(top_buy, self._floor(mid))
        if inv > 0.5 and spread > 1.5 * tick:
            top_sell = min(top_sell, self._ceil(mid))

        buy_px = min(top_buy, self._floor(res - buy_edge), ba - tick)
        sell_px = max(top_sell, self._ceil(res + sell_edge), bb + tick)
        if sell_px - buy_px < 0.5 * tick:
            if inv > 0:
                buy_px = sell_px - tick
            else:
                sell_px = buy_px + tick

        gap_px = max(tick, self._ceil(max(0.5 * fast, 0.2 * spread)))

        allow_buy = momentum >= 0 and take_side != -1
        allow_sell = momentum <= 0 and take_side != 1

        for i in range(4):
            if allow_buy and buy_room > 0:
                buy_room -= add("buy", self._floor(buy_px - i * gap_px), buy_room)
            if allow_sell and sell_room > 0:
                sell_room -= add("sell", self._ceil(sell_px + i * gap_px), sell_room)

        return orders
