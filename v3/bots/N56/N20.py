import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with an online-learned short-horizon signal,
    fill-markout-based quote widening, and protection against sharp moves."""

    H = 5          # prediction / markout horizon in steps
    WARMUP = 20    # steps before quoting
    NF = 5         # number of features

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.soft_pos = max(1, int(0.6 * self.max_pos))

        self.n = 0
        self.mids = []
        self.ema_fast = None
        self.ema_slow = None
        self.var_fast = (0.5 * self.tick) ** 2
        self.var_slow = (0.5 * self.tick) ** 2
        self.avg_spread = None

        # Recursive least squares for the short-horizon mid move
        self.w = np.zeros(self.NF)
        self.P = np.eye(self.NF) * 0.05
        self.pending = []
        self.skill_xy = 0.0
        self.skill_xx = 0.0
        self.n_scored = 0

        # Adverse selection estimate from own fills
        self.last_pos = 0
        self.fills = []
        self.adverse = 0.0

    # ---------- helpers ----------

    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-6) * self.tick, 6)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-6) * self.tick, 6)

    def _update_stats(self, mid, spread):
        if self.mids:
            d2 = (mid - self.mids[-1]) ** 2
            self.var_fast += 0.10 * (d2 - self.var_fast)
            a = max(0.01, 1.0 / (self.n + 2.0))
            floor = (0.25 * self.tick) ** 2
            capped = min(d2, 25.0 * max(self.var_slow, floor))
            self.var_slow += a * (capped - self.var_slow)
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
            self.avg_spread = spread
        else:
            self.ema_fast += 0.20 * (mid - self.ema_fast)
            self.ema_slow += 0.02 * (mid - self.ema_slow)
            self.avg_spread += 0.02 * (spread - self.avg_spread)
        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-100:]

    def _features(self, obs, mid, sigma):
        bids, asks = obs["bids"], obs["asks"]
        qb, qa = float(bids[0][1]), float(asks[0][1])
        top = (qb - qa) / max(qb + qa, 1e-9)
        db = float(sum(q for _, q in bids[:5]))
        da = float(sum(q for _, q in asks[:5]))
        deep = (db - da) / max(db + da, 1e-9)
        vols = list(obs.get("trade_volumes") or [])[-10:]
        tot = float(sum(abs(v) for v in vols))
        flow = float(sum(vols)) / tot if tot > 0 else 0.0
        mom = max(-3.0, min(3.0, (mid - self.ema_fast) / (2.0 * sigma)))
        dev = max(-3.0, min(3.0, (mid - self.ema_slow) / (6.0 * sigma)))
        return np.array([top, deep, flow, mom, dev], dtype=float)

    def _learn(self, mid):
        while self.pending and self.n - self.pending[0][0] >= self.H:
            _, x, m0, scale, pred = self.pending.pop(0)
            y = max(-4.0, min(4.0, (mid - m0) / scale))
            # Score the prediction made before this outcome was known
            self.skill_xy = 0.998 * self.skill_xy + pred * y
            self.skill_xx = 0.998 * self.skill_xx + pred * pred
            self.n_scored += 1
            lam = 0.9995
            Px = self.P @ x
            k = Px / (lam + float(x @ Px))
            self.w = self.w + k * (y - float(self.w @ x))
            self.P = (self.P - np.outer(k, Px)) / lam
            self.P = 0.5 * (self.P + self.P.T)
            if float(np.trace(self.P)) > 10.0 or not np.all(np.isfinite(self.P)):
                self.P = np.eye(self.NF) * 0.01
            if not np.all(np.isfinite(self.w)):
                self.w = np.zeros(self.NF)

    def _track_fills(self, pos, mid):
        dpos = pos - self.last_pos
        if dpos != 0 and len(self.mids) >= 2:
            sign = 1 if dpos > 0 else -1
            self.fills.append((self.n, sign, self.mids[-2]))
        self.last_pos = pos
        self.adverse *= 0.999
        while self.fills and self.n - self.fills[0][0] >= self.H:
            _, sign, m0 = self.fills.pop(0)
            cost = -sign * (mid - m0)
            self.adverse += 0.04 * (cost - self.adverse)

    # ---------- main ----------

    def on_tick(self, obs: dict) -> list:
        try:
            return self._step(obs)
        except Exception:
            return []

    def _step(self, obs):
        bids, asks = obs.get("bids"), obs.get("asks")
        if not bids or not asks:
            return []
        bb, ba = float(obs["best_bid"]), float(obs["best_ask"])
        if not (math.isfinite(bb) and math.isfinite(ba)) or ba <= bb:
            return []

        tick = self.tick
        mid = 0.5 * (bb + ba)
        spread = ba - bb
        pos = int(obs.get("position", 0))

        self._update_stats(mid, spread)
        self._learn(mid)
        self._track_fills(pos, mid)

        slow_sigma = max(math.sqrt(self.var_slow), 0.25 * tick)
        sigma = max(math.sqrt(self.var_fast), slow_sigma)
        root_h = math.sqrt(self.H)
        scale = slow_sigma * root_h

        x = self._features(obs, mid, slow_sigma)
        pred = max(-2.0, min(2.0, float(self.w @ x)))
        self.pending.append((self.n, x, mid, scale, pred))
        self.n += 1

        if self.n < self.WARMUP:
            return []

        # Shrink the signal by its measured out-of-sample usefulness
        trust = 0.0
        if self.n_scored > 50:
            trust = max(0.0, min(1.0, self.skill_xy / (self.skill_xx + 2.0)))
        alpha = trust * pred * scale

        # Sharp-move detection
        k = min(self.H, len(self.mids) - 1)
        move = mid - self.mids[-1 - k]
        shock = 0
        if abs(move) > max(4.0 * scale, 4.0 * tick):
            shock = 1 if move > 0 else -1

        # Inventory-adjusted fair value
        half = 0.5 * spread
        risk_unit = max(tick, 0.5 * self.avg_spread, sigma * root_h)
        fair = mid + alpha
        reservation = fair - risk_unit * (pos / float(self.max_pos))

        adv_cap = 1.5 * max(0.5 * self.avg_spread, 2.0 * tick)
        adv = max(0.0, min(adv_cap, self.adverse))
        edge = max(0.5 * tick, 0.15 * sigma, adv)
        if shock:
            edge += sigma
        reduce_edge = min(edge, 0.25 * tick)

        buy_edge = reduce_edge if pos < 0 else edge
        sell_edge = reduce_edge if pos > 0 else edge

        orders = []

        # Cut inventory that is on the wrong side of a sharp move
        if (shock and pos * shock < 0 and abs(pos) > 0.3 * self.max_pos
                and alpha * pos <= 0
                and spread <= 2.0 * self.avg_spread + tick):
            q = min(self.max_qty, abs(pos))
            if pos > 0:
                return [{"side": "sell", "type": "limit",
                         "price": round(bb, 6), "qty": int(q)}]
            return [{"side": "buy", "type": "limit",
                     "price": round(ba, 6), "qty": int(q)}]

        # Cross the spread only when a proven signal pays for it
        took = 0
        if self.n_scored > 300 and trust > 0.3 and not shock:
            hurdle = 0.5 * tick + 0.25 * sigma
            if reservation - ba > hurdle and pos < self.soft_pos:
                q = min(self.max_qty, self.soft_pos - pos)
                orders.append({"side": "buy", "type": "limit",
                               "price": round(ba, 6), "qty": int(q)})
                took = 1
            elif bb - reservation > hurdle and pos > -self.soft_pos:
                q = min(self.max_qty, self.soft_pos + pos)
                orders.append({"side": "sell", "type": "limit",
                               "price": round(bb, 6), "qty": int(q)})
                took = -1

        # Passive quotes: improve by one tick when the spread is wide enough
        improve = tick if spread > 2.5 * tick else 0.0
        bid_px = self._floor(min(bb + improve, reservation - buy_edge, ba - tick))
        ask_px = self._ceil(max(ba - improve, reservation + sell_edge, bb + tick))
        step = max(tick, self._ceil(max(0.5 * sigma, 0.25 * half)))

        buy_room = self.soft_pos - pos
        sell_room = self.soft_pos + pos
        if took > 0:
            buy_room -= orders[0]["qty"]
        elif took < 0:
            sell_room -= orders[0]["qty"]

        # During a sharp move, do not add inventory against it
        if shock < 0:
            buy_room = min(buy_room, max(0, -pos))
        elif shock > 0:
            sell_room = min(sell_room, max(0, pos))

        # Never quote against our own aggressive order
        if took > 0:
            sell_room = 0
        elif took < 0:
            buy_room = 0

        for lvl in range(3):
            if buy_room > 0 and len(orders) < self.max_orders:
                p = self._floor(bid_px - lvl * step)
                q = int(min(self.max_qty, buy_room))
                if p > 0 and q > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": p, "qty": q})
                    buy_room -= q
            if sell_room > 0 and len(orders) < self.max_orders:
                p = self._ceil(ask_px + lvl * step)
                q = int(min(self.max_qty, sell_room))
                if p > 0 and q > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": p, "qty": q})
                    sell_room -= q

        return orders[:self.max_orders]
