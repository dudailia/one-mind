import math
import numpy as np


class Strategy:
    """Adaptive market maker with inventory control, an online-learned
    short-horizon signal, and protection against fast directional moves."""

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.soft_pos = max(1, int(0.6 * self.max_pos))
        self.n = 0
        self.mids = []
        self.var_slow = None
        self.var_fast = None
        self.ema_slow = None

        # Online regression: predicts the normalized mid change over h steps
        self.h = 5
        self.k = 6
        self.w = np.zeros(self.k)
        self.P = np.eye(self.k) / 50.0
        self.lam = 0.999
        self.pending = []
        self.e_py = 0.0
        self.e_pp = 1e-6
        self.n_learn = 0

        # Fill quality tracking
        self.last_pos = 0
        self.last_cash = None
        self.last_taker = False
        self.fills = []
        self.markout = 0.0
        self.edge_mult = 1.0

        # Fast-move handling
        self.trend_dir = 0
        self.trend_until = -1
        self.event = None
        self.event_block = -1
        self.rebound = None

    def on_tick(self, obs: dict) -> list:
        try:
            return self._step(obs)
        except Exception:
            self.last_taker = True
            return []

    # ---------- helpers ----------
    def _valid(self, x):
        return x is not None and math.isfinite(x) and x > 0

    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-6) * self.tick, 6)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-6) * self.tick, 6)

    def _clip(self, v, c=4.0):
        return max(-c, min(c, v))

    def _ret(self, k):
        if len(self.mids) <= k:
            return 0.0
        return self.mids[-1] - self.mids[-1 - k]

    def _take(self, side, qty, limit_price, room):
        """Build up to two marketable limit orders within the given room."""
        out = []
        qty = int(min(qty, room))
        while qty > 0 and len(out) < min(2, self.max_orders):
            q = int(min(qty, self.max_qty))
            out.append({"side": side, "type": "limit",
                        "price": round(limit_price, 6), "qty": q})
            qty -= q
        return out

    def _update_vol(self, mid):
        if self.var_slow is None:
            self.var_slow = (1.0 * self.tick) ** 2
            self.var_fast = self.var_slow
            self.ema_slow = mid
            return
        d = self._ret(1)
        cap = 4.0 * math.sqrt(self.var_slow) + self.tick
        dc = max(-cap, min(cap, d))
        a = 0.05 if self.n < 60 else 0.01
        self.var_slow += a * (dc * dc - self.var_slow)
        self.var_fast += 0.1 * (d * d - self.var_fast)
        self.var_slow = max(self.var_slow, (0.2 * self.tick) ** 2)
        self.ema_slow += 0.02 * (mid - self.ema_slow)

    def _learn(self, mid):
        while self.pending and self.pending[0][0] <= self.n - self.h:
            _, x, m0, s0, pred = self.pending.pop(0)
            y = max(-6.0, min(6.0, (mid - m0) / s0))
            self.e_py += 0.01 * (pred * y - self.e_py)
            self.e_pp += 0.01 * (pred * pred - self.e_pp)
            Px = self.P.dot(x)
            g = Px / (self.lam + float(x.dot(Px)))
            self.w = self.w + g * (y - float(self.w.dot(x)))
            self.P = (self.P - np.outer(g, Px)) / self.lam
            self.P = 0.5 * (self.P + self.P.T)
            if float(np.trace(self.P)) > 10.0:
                self.P = np.eye(self.k) / 50.0
            self.n_learn += 1

    def _track_fills(self, mid, pos, cash):
        if self.last_cash is not None:
            dq = pos - self.last_pos
            if dq != 0 and not self.last_taker:
                px = -(cash - self.last_cash) / dq
                if abs(px - mid) < 0.05 * mid:
                    self.fills.append((self.n, px, 1 if dq > 0 else -1))
        self.last_pos = pos
        self.last_cash = cash
        while self.fills and self.fills[0][0] <= self.n - self.h:
            _, px, sgn = self.fills.pop(0)
            self.markout += 0.05 * (sgn * (mid - px) - self.markout)
            if self.markout < 0:
                self.edge_mult = min(4.0, self.edge_mult * 1.04)
            else:
                self.edge_mult = max(0.7, self.edge_mult * 0.98)

    def _update_trend(self, mid, spread, sig):
        if self.n < 25:
            return
        r5, r20 = self._ret(5), self._ret(20)
        z5 = r5 / (sig * math.sqrt(5.0))
        z20 = r20 / (sig * math.sqrt(20.0))
        direction = 0
        if abs(z5) > 4.0 and abs(r5) > 2.0 * spread:
            direction = 1 if r5 > 0 else -1
        elif abs(z20) > 4.0 and abs(r20) > 2.0 * spread and r5 * r20 > 0:
            direction = 1 if r20 > 0 else -1

        if direction != 0:
            self.trend_dir = direction
            self.trend_until = self.n + 5
            if (self.event is None and self.rebound is None
                    and self.n > self.event_block):
                self.event = {"dir": direction, "anchor": self.mids[-21],
                              "ext": mid, "start": self.n}
        elif self.n > self.trend_until:
            self.trend_dir = 0

        # Wait for a large move to turn before trading its reversal
        ev = self.event
        if ev is not None:
            d = ev["dir"]
            if d * (mid - ev["ext"]) > 0:
                ev["ext"] = mid
            size = d * (ev["ext"] - ev["anchor"])
            back = d * (ev["ext"] - mid)
            if self.n - ev["start"] > 300 or back > 0.6 * max(size, sig):
                self.event = None
                self.event_block = self.n + 50
            elif (size > 10.0 * sig and size > 4.0 * spread
                  and back > 0.2 * size and back > 2.0 * sig
                  and d * self._ret(3) < 0):
                self.rebound = {
                    "dir": -d,
                    "tp": ev["anchor"] + d * 0.35 * size,
                    "stop": ev["ext"] + d * 0.05 * size,
                    "end": self.n + 150,
                }
                self.event = None
                self.trend_dir = 0
                self.trend_until = -1

        rb = self.rebound
        if rb is not None:
            d = rb["dir"]
            if (d * (mid - rb["tp"]) >= 0 or d * (mid - rb["stop"]) <= 0
                    or self.n >= rb["end"]):
                self.rebound = None
                self.event_block = self.n + 100

    # ---------- main logic ----------
    def _step(self, obs):
        bb, ba = obs.get("best_bid"), obs.get("best_ask")
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        if not self._valid(bb) or not self._valid(ba) or ba <= bb:
            self.last_pos, self.last_cash = pos, cash
            self.last_taker = False
            return []

        tick = self.tick
        mid = 0.5 * (bb + ba)
        spread = ba - bb
        self.n += 1
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-200:]

        self._update_vol(mid)
        self._learn(mid)
        self._track_fills(mid, pos, cash)
        sig = math.sqrt(self.var_slow)
        vol = max(sig, math.sqrt(self.var_fast))
        self._update_trend(mid, spread, sig)

        # Features from the book, recent trades and price history
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        qb = float(bids[0][1]) if bids else 0.0
        qa = float(asks[0][1]) if asks else 0.0
        imb1 = (qb - qa) / (qb + qa) if qb + qa > 0 else 0.0
        sb = sum(float(b[1]) for b in bids)
        sa = sum(float(a[1]) for a in asks)
        imb5 = (sb - sa) / (sb + sa) if sb + sa > 0 else 0.0

        vols = np.asarray(obs.get("trade_volumes") or [], dtype=float)
        flow = 0.0
        if len(vols) > 0:
            wt = 0.9 ** np.arange(len(vols) - 1, -1, -1)
            den = float(np.sum(wt * np.abs(vols)))
            if den > 0:
                flow = float(np.sum(wt * vols)) / den

        x = np.array([
            imb1, imb5, flow,
            self._clip(self._ret(1) / sig),
            self._clip(self._ret(5) / (sig * math.sqrt(5.0))),
            self._clip((mid - self.ema_slow) / (sig * 7.0)),
        ])
        pred = self._clip(float(self.w.dot(x)), 5.0)
        self.pending.append((self.n, x, mid, sig, pred))

        # Use the learned signal only to the extent it has worked so far
        learned = self.n_learn > 150
        if learned:
            skill = max(0.0, min(1.0, self.e_py / max(self.e_pp, 1e-6)))
            alpha = skill * pred * sig
        else:
            alpha = 0.2 * spread * imb1
        fair = mid + alpha

        # Target inventory is zero except during a reversal trade
        target = 0
        if self.rebound is not None:
            target = int(0.4 * self.max_pos) * self.rebound["dir"]

        buy_room = max(0, self.max_pos - pos)
        sell_room = max(0, self.max_pos + pos)

        slip = max(tick, self._ceil(0.5 * vol))
        small = max(1, int(0.1 * self.max_pos))
        td = self.trend_dir

        # Aggressive orders: cut risk, enter a reversal, or act on the signal
        orders = []
        if td < 0 and pos > small and target <= 0:
            orders = self._take("sell", min(2 * self.max_qty, pos),
                                self._floor(bb - slip), sell_room)
        elif td > 0 and pos < -small and target >= 0:
            orders = self._take("buy", min(2 * self.max_qty, -pos),
                                self._ceil(ba + slip), buy_room)
        elif target > 0 and pos < target:
            orders = self._take("buy", min(self.max_qty, target - pos),
                                self._ceil(ba), buy_room)
        elif target < 0 and pos > target:
            orders = self._take("sell", min(self.max_qty, pos - target),
                                self._floor(bb), sell_room)
        elif learned and td == 0 and target == 0:
            need = 0.5 * spread + 0.5 * vol + 0.5 * tick
            half_cap = self.max_pos // 2
            if alpha > need and pos < half_cap:
                orders = self._take("buy", min(self.max_qty, half_cap - pos),
                                    self._ceil(ba), buy_room)
            elif alpha < -need and pos > -half_cap:
                orders = self._take("sell", min(self.max_qty, half_cap + pos),
                                    self._floor(bb), sell_room)

        taker = len(orders) > 0
        took_side = orders[0]["side"] if taker else None
        took_qty = sum(o["qty"] for o in orders)
        if took_side == "buy":
            buy_room -= took_qty
        elif took_side == "sell":
            sell_room -= took_qty

        # Passive quotes around an inventory-adjusted fair value
        inv = (pos - target) / float(self.max_pos)
        reserve = fair - inv * (0.5 * spread + 1.5 * vol + tick)
        edge = max(0.5 * tick, 0.35 * vol) * self.edge_mult

        improve = tick if spread > 2.5 * tick else 0.0
        bid = min(self._floor(reserve - edge), round(bb + improve, 6))
        ask = max(self._ceil(reserve + edge), round(ba - improve, 6))
        bid = min(bid, round(ba - tick, 6))
        ask = max(ask, round(bb + tick, 6))
        if bid >= ask:
            bid, ask = self._floor(bb), self._ceil(ba)

        buy_cap = min(buy_room, max(0, self.soft_pos - pos))
        sell_cap = min(sell_room, max(0, self.soft_pos + pos))

        # In a fast move, only quote the side that is safe or cuts exposure
        if td < 0:
            buy_cap = min(buy_cap, max(0, -pos))
        elif td > 0:
            sell_cap = min(sell_cap, max(0, pos))
        if target > 0:
            sell_cap = min(sell_cap, max(0, pos - target))
        elif target < 0:
            buy_cap = min(buy_cap, max(0, target - pos))

        # Never quote against an aggressive order sent this step
        if took_side == "buy":
            sell_cap = 0
        elif took_side == "sell":
            buy_cap = 0

        gap = max(tick, self._ceil(0.5 * vol))
        for i in range(4):
            if len(orders) < self.max_orders and buy_cap > 0:
                price = round(bid - i * gap, 6)
                q = int(min(self.max_qty, buy_cap))
                if price > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": price, "qty": q})
                    buy_cap -= q
            if len(orders) < self.max_orders and sell_cap > 0:
                price = round(ask + i * gap, 6)
                q = int(min(self.max_qty, sell_cap))
                orders.append({"side": "sell", "type": "limit",
                               "price": price, "qty": q})
                sell_cap -= q

        self.last_taker = taker
        return orders[:self.max_orders]
