import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with an online short-horizon forecast,
    markout-based quote widening and a price-shock state machine."""

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.n = 0

        # volatility per step, in ticks
        self.var_fast = 1.0
        self.var_slow = 1.0

        # online regression (recursive least squares)
        self.h = 5
        self.k = 6
        self.w = np.zeros(self.k)
        self.P = np.eye(self.k) * 1.0
        self.lam = 0.9995
        self.pending = []
        self.samples = 0
        self.e_py = 0.0
        self.e_pp = 1e-6

        # fill quality tracking
        self.prev_pos = 0
        self.prev_cash = None
        self.prev_aggressive = False
        self.fills = []
        self.markout = 0.0
        self.widen = 0.0

        # shock state machine
        self.mode = "normal"
        self.shock_dir = 0
        self.anchor = 0.0
        self.extreme = 0.0
        self.extreme_step = 0
        self.mode_step = 0

    # ---------- helpers ----------
    def _valid(self, x):
        try:
            return x is not None and math.isfinite(float(x)) and float(x) > 0
        except Exception:
            return False

    def _features(self, obs, mid, bb, ba):
        t = self.tick
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        qb1 = float(bids[0][1]) if bids else 1.0
        qa1 = float(asks[0][1]) if asks else 1.0
        qb = sum(float(q) for _, q in bids)
        qa = sum(float(q) for _, q in asks)
        imb1 = (qb1 - qa1) / max(qb1 + qa1, 1.0)
        imb5 = (qb - qa) / max(qb + qa, 1.0)

        m = self.mids
        r1 = (mid - m[-2]) / t if len(m) > 1 else 0.0
        r5 = (mid - m[-6]) / t if len(m) > 5 else 0.0
        r20 = (mid - m[-21]) / t if len(m) > 20 else 0.0
        s = max(math.sqrt(self.var_slow), 0.5)

        vols = obs.get("trade_volumes") or []
        last = [float(v) for v in vols[-12:]]
        tot = sum(abs(v) for v in last)
        flow = sum(last) / tot if tot > 0 else 0.0

        x = np.array([
            imb1,
            imb5,
            max(-4.0, min(4.0, r1 / s)),
            max(-4.0, min(4.0, r5 / (s * 2.24))),
            max(-4.0, min(4.0, r20 / (s * 4.47))),
            flow,
        ])
        micro = imb1 * (ba - bb) / 2.0 / t
        return x, micro

    def _learn(self, mid):
        while self.pending and self.n - self.pending[0][0] >= self.h:
            _, x, m0, pred = self.pending.pop(0)
            y = (mid - m0) / self.tick
            cap = 5.0 * math.sqrt(self.var_slow * self.h) + 1.0
            y = max(-cap, min(cap, y))
            self.e_py = 0.995 * self.e_py + 0.005 * pred * y
            self.e_pp = 0.995 * self.e_pp + 0.005 * pred * pred
            Px = self.P.dot(x)
            g = Px / (self.lam + float(x.dot(Px)))
            self.w = self.w + g * (y - float(self.w.dot(x)))
            self.P = (self.P - np.outer(g, Px)) / self.lam
            self.P = 0.5 * (self.P + self.P.T)
            if float(np.trace(self.P)) > 100.0 or not np.all(np.isfinite(self.w)):
                self.P = np.eye(self.k) * 0.1
                if not np.all(np.isfinite(self.w)):
                    self.w = np.zeros(self.k)
            self.samples += 1

    def _track_fills(self, pos, cash, mid):
        if self.prev_cash is not None:
            dpos = pos - self.prev_pos
            if dpos != 0 and not self.prev_aggressive:
                self.fills.append((self.n, dpos, cash - self.prev_cash))
        self.prev_pos = pos
        self.prev_cash = cash
        while self.fills and self.n - self.fills[0][0] >= self.h:
            _, dq, dc = self.fills.pop(0)
            pnl = (dc + dq * mid) / abs(dq) / self.tick
            pnl = max(-20.0, min(20.0, pnl))
            self.markout = 0.95 * self.markout + 0.05 * pnl
            if self.markout < 0.0:
                self.widen = min(6.0, self.widen + 0.1)
            elif self.markout > 0.4:
                self.widen = max(0.0, self.widen - 0.1)
        # slowly forget widening so that quoting can resume
        self.widen = max(0.0, self.widen - 0.002)

    def _update_mode(self, mid):
        m = self.mids
        t = self.tick
        if self.mode == "normal":
            if len(m) < 40:
                return
            sig10 = max(math.sqrt(self.var_slow * 10.0), 2.0) * t
            move = mid - m[-11]
            anchor = float(np.median(m[-200:]))
            dist = mid - anchor
            if abs(move) > 4.0 * sig10 and abs(dist) > 4.0 * sig10 and move * dist > 0:
                self.mode = "shock"
                self.shock_dir = 1 if move > 0 else -1
                self.anchor = anchor
                self.extreme = mid
                self.extreme_step = self.n
                self.mode_step = self.n
            return

        if (mid - self.extreme) * self.shock_dir > 0:
            size = abs(self.extreme - self.anchor)
            beyond = abs(mid - self.extreme)
            self.extreme = mid
            self.extreme_step = self.n
            if self.mode == "revert" and beyond > max(0.05 * size, 2 * t):
                self.mode = "shock"
                self.mode_step = self.n

        total = abs(self.extreme - self.anchor)
        retraced = (self.extreme - mid) * self.shock_dir
        if self.mode == "shock":
            if self.n - self.extreme_step >= 8 or retraced > 0.2 * total:
                self.mode = "revert"
                self.mode_step = self.n
        if self.mode == "revert":
            if retraced > 0.6 * total or self.n - self.mode_step > 120:
                self.mode = "normal"

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._step(obs)
        except Exception:
            self.prev_aggressive = True
            return []

    def _step(self, obs):
        t = self.tick
        bb, ba = obs.get("best_bid"), obs.get("best_ask")
        if not self._valid(bb) or not self._valid(ba) or float(ba) <= float(bb):
            self.prev_aggressive = True
            return []
        bb, ba = float(bb), float(ba)
        mid = 0.5 * (bb + ba)
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        self.n += 1

        if self.mids:
            d = (mid - self.mids[-1]) / t
            self.var_fast = 0.9 * self.var_fast + 0.1 * d * d
            d2 = min(d * d, 16.0 * max(self.var_slow, 0.25))
            self.var_slow = 0.99 * self.var_slow + 0.01 * d2
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-300:]

        self._learn(mid)
        self._track_fills(pos, cash, mid)
        self._update_mode(mid)
        self.prev_aggressive = False

        x, micro = self._features(obs, mid, bb, ba)
        pred = float(self.w.dot(x))
        self.pending.append((self.n, x, mid, pred))

        sigma = math.sqrt(max(self.var_fast, self.var_slow))
        sig_h = math.sqrt(self.var_slow * self.h)
        skill = max(0.0, min(1.0, self.e_py / max(self.e_pp, 1e-6)))
        if self.samples < 150:
            alpha = 0.3 * micro
        else:
            alpha = skill * pred
        a_cap = 2.0 * sig_h + 0.5
        alpha = max(-a_cap, min(a_cap, alpha))

        orders = []
        room = {"buy": self.max_pos - pos, "sell": self.max_pos + pos}

        def add(side, price, qty):
            qty = int(min(qty, self.max_qty, room[side]))
            if qty <= 0 or len(orders) >= self.max_orders or price <= 0:
                return
            orders.append({"side": side, "type": "limit",
                           "price": round(round(price / t) * t, 6),
                           "qty": qty})
            room[side] -= qty

        # Fast directional move: never add against it, cut losing inventory
        if self.mode == "shock":
            if pos * self.shock_dir < 0:
                self.prev_aggressive = True
                left = min(abs(pos), 2 * self.max_qty)
                while left > 0:
                    q = min(left, self.max_qty)
                    if pos > 0:
                        add("sell", bb - 2 * t, q)
                    else:
                        add("buy", ba + 2 * t, q)
                    left -= q
            elif pos != 0:
                # winning inventory: take profit passively
                q = min(abs(pos), self.max_qty)
                if pos > 0:
                    add("sell", ba, q)
                else:
                    add("buy", bb, q)
            return orders

        target = 0
        if self.mode == "revert":
            target = int(-self.shock_dir * 0.35 * self.max_pos)

        inv = (pos - target) / float(self.max_pos)
        half_spread = (ba - bb) / 2.0 / t

        # Take liquidity only when the validated forecast covers the cost
        taken = None
        if self.mode == "normal" and self.samples > 300 and skill > 0.3:
            need = half_spread + 1.0 + 0.3 * sigma
            lim = 0.5 * self.max_pos
            if alpha > need and pos < lim:
                add("buy", ba, self.max_qty)
                taken = "buy"
            elif alpha < -need and pos > -lim:
                add("sell", bb, self.max_qty)
                taken = "sell"
            if taken:
                self.prev_aggressive = True

        # Reservation price and quotes, in ticks
        risk = max(1.0, sigma, 0.7 * half_spread)
        res = mid / t + alpha - 2.5 * inv * risk
        half = max(0.6, 0.5 * sigma) + self.widen
        bb_i, ba_i = int(round(bb / t)), int(round(ba / t))

        bid_i = int(math.floor(res - half + 1e-9))
        ask_i = int(math.ceil(res + half - 1e-9))
        # improve the touch by at most one tick, and never cross
        bid_i = min(bid_i, bb_i + 1, ba_i - 1)
        ask_i = max(ask_i, ba_i - 1, bb_i + 1)
        if ask_i <= bid_i:
            if inv > 0:
                bid_i = ask_i - 1
            else:
                ask_i = bid_i + 1

        gap = max(1, int(round(0.7 * sigma)))
        calm = self.var_fast < 9.0 * max(self.var_slow, 0.25)
        levels = 3 if calm else 1

        for i in range(levels):
            for side in ("buy", "sell"):
                if taken is not None and side != taken:
                    continue
                sgn = 1 if side == "buy" else -1
                load = inv * sgn  # positive when this side adds inventory
                if load > 0.6:
                    continue
                size = self.max_qty
                if load > 0:
                    size = max(1, int(round(self.max_qty * (1.0 - load / 0.7))))
                if side == "buy":
                    add("buy", (bid_i - i * gap) * t, size)
                else:
                    add("sell", (ask_i + i * gap) * t, size)

        return orders
