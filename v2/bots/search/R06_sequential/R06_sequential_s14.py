# Strategy: Online recursive-least-squares autoregressive forecaster that learns, with exponential forgetting, how multi-scale block returns (5/10/20/40-step) and spread state predict the next 10-step mid move, then sizes a skill-weighted target inventory from that forecast and works toward it with skewed passive quotes plus market orders, forcing small trades when idle.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.H = 10            # forecast horizon (steps)
        self.need = 41         # history needed to build features
        self.mids = []
        self.spreads = []
        self.feat_hist = []    # features stored per step (None if unavailable)
        self.sig = None        # EWMA abs 1-step mid change
        self.spr_avg = None

        self.dim = 7
        self.lam = 0.995
        self.w = np.zeros(self.dim)
        self.P = np.eye(self.dim) * 50.0
        self.mse = 1.0
        self.var = 1.0
        self.n_upd = 0

        self.last_pos = None
        self.idle = 0
        self.flip = 1

    # ---------- helpers ----------
    def _features(self, t):
        m = self.mids
        if t < self.need - 1:
            return None
        s = max(self.sig, 0.25 * self.tick)
        def r(a, b):
            return (m[t - a] - m[t - b]) / (s * math.sqrt(b - a))
        f1 = r(0, 5)
        f2 = r(5, 10)
        f3 = r(10, 20)
        f4 = r(20, 40)
        sp = self.spreads[t]
        spn = (sp - self.spr_avg) / max(self.spr_avg, self.tick)
        # interaction: short return conditioned on spread regime
        f6 = f1 * max(-1.0, min(1.0, spn))
        x = np.array([1.0, f1, f2, f3, f4, max(-3.0, min(3.0, spn)), f6])
        return np.clip(x, -6.0, 6.0)

    def _rls_update(self, x, y):
        Px = self.P @ x
        denom = self.lam + float(x @ Px)
        if denom <= 1e-9:
            return
        k = Px / denom
        pred = float(self.w @ x)
        err = y - pred
        self.mse = 0.98 * self.mse + 0.02 * err * err
        self.var = 0.98 * self.var + 0.02 * y * y
        self.w = self.w + k * err
        self.P = (self.P - np.outer(k, Px)) / self.lam
        self.P = 0.5 * (self.P + self.P.T)
        tr = float(np.trace(self.P))
        if not np.isfinite(tr) or tr > 1e5 or not np.all(np.isfinite(self.w)):
            self.P = np.eye(self.dim) * 50.0
            if not np.all(np.isfinite(self.w)):
                self.w = np.zeros(self.dim)
        self.w = np.clip(self.w, -5.0, 5.0)
        self.n_upd += 1

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        mid = float(obs["mid"])
        bb = float(obs["best_bid"])
        ba = float(obs["best_ask"])
        spread = float(obs.get("spread", ba - bb))
        pos = int(obs["position"])
        if not (math.isfinite(mid) and math.isfinite(bb) and math.isfinite(ba)) or ba <= bb:
            if math.isfinite(mid):
                bb, ba = mid - self.tick, mid + self.tick
                spread = 2 * self.tick
            else:
                return []

        # idle tracking
        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        # state updates
        if self.mids:
            d = abs(mid - self.mids[-1])
            self.sig = d if self.sig is None else 0.97 * self.sig + 0.03 * d
        else:
            self.sig = self.tick
        self.spr_avg = spread if self.spr_avg is None else 0.99 * self.spr_avg + 0.01 * spread
        self.mids.append(mid)
        self.spreads.append(spread)
        t = len(self.mids) - 1
        x_now = self._features(t)
        self.feat_hist.append(x_now)

        # learn from features H steps ago
        tp = t - self.H
        if tp >= 0 and self.feat_hist[tp] is not None:
            s = max(self.sig, 0.25 * self.tick)
            y = (self.mids[t] - self.mids[tp]) / (s * math.sqrt(self.H))
            y = max(-6.0, min(6.0, y))
            self._rls_update(self.feat_hist[tp], y)

        # trim memory
        if len(self.mids) > 400:
            cut = len(self.mids) - 200
            self.mids = self.mids[cut:]
            self.spreads = self.spreads[cut:]
            self.feat_hist = self.feat_hist[cut:]

        # target inventory
        target = 0
        pred = 0.0
        if x_now is not None and self.n_upd >= 20:
            pred = float(self.w @ x_now)
            skill = 1.0 - self.mse / max(self.var, 1e-9)
            conf = 0.35 + 0.65 * max(0.0, min(1.0, skill * 4.0))
            target = int(round(self.max_pos * math.tanh(2.5 * pred * conf)))
        target = max(-self.max_pos, min(self.max_pos, target))
        gap = target - pos

        orders = []
        room_buy = self.max_pos - pos
        room_sell = self.max_pos + pos

        # aggressive catch-up on large gaps
        if abs(gap) > 12:
            q = min(self.max_qty, abs(gap) - 6)
            if gap > 0:
                q = min(q, room_buy)
                if q > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
                    room_buy -= q
            else:
                q = min(q, room_sell)
                if q > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                    room_sell -= q
        elif self.idle >= 2:
            # forced small trade to stay active
            if gap != 0:
                dirn = 1 if gap > 0 else -1
            elif pred != 0.0:
                dirn = 1 if pred > 0 else -1
            else:
                dirn = self.flip
                self.flip = -self.flip
            if dirn > 0 and room_buy <= 0:
                dirn = -1
            if dirn < 0 and room_sell <= 0:
                dirn = 1
            q = max(1, min(3, abs(gap)))
            if dirn > 0:
                q = min(q, room_buy)
                if q > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
                    room_buy -= q
            else:
                q = min(q, room_sell)
                if q > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                    room_sell -= q

        # skewed passive quotes
        wide = spread >= 2.5 * self.tick
        bid_px = bb + self.tick if wide else bb
        ask_px = ba - self.tick if wide else ba
        if bid_px >= ask_px:
            bid_px, ask_px = bb, ba
        base = 3
        bq = base + max(0, gap) // 2
        aq = base + max(0, -gap) // 2
        if gap < -20:
            bq = 1
        if gap > 20:
            aq = 1
        bq = int(min(self.max_qty, bq, room_buy))
        aq = int(min(self.max_qty, aq, room_sell))
        if bq > 0 and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit", "price": self._rp(bid_px), "qty": bq})
        if aq > 0 and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit", "price": self._rp(ask_px), "qty": aq})

        # second layer one tick behind, in direction of gap
        if len(orders) < self.max_orders and abs(gap) > 4:
            if gap > 0:
                q = int(min(self.max_qty, abs(gap) // 3, room_buy - bq))
                if q > 0:
                    orders.append({"side": "buy", "type": "limit", "price": self._rp(bb - self.tick), "qty": q})
            else:
                q = int(min(self.max_qty, abs(gap) // 3, room_sell - aq))
                if q > 0:
                    orders.append({"side": "sell", "type": "limit", "price": self._rp(ba + self.tick), "qty": q})

        return orders[: self.max_orders]
