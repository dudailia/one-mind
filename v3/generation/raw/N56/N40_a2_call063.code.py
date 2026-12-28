import math
import numpy as np


class Strategy:
    """Adaptive passive market maker.

    - quotes around a fair value (mid + learned short-horizon alpha)
    - skews quotes against inventory
    - widens by the measured adverse selection of its own fills
    - during abrupt moves, stops quoting against the move and cuts losing inventory
    - crosses the spread only when the learned edge clearly exceeds the cost
    """

    H = 5          # prediction / markout horizon in steps
    K = 6          # number of regression features
    MOM = 10       # look-back for abrupt move detection

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.soft = max(1, int(0.6 * self.max_pos))

        self.mids = []
        self.fairs = []
        self.feats = []
        self.preds = []
        self.dpos = []
        self.last_pos = 0

        self.var_fast = None
        self.var_slow = None
        self.ema_slow = None

        self.A = np.eye(self.K) * 20.0
        self.b = np.zeros(self.K)
        self.w = np.zeros(self.K)
        self.n = 0
        self.s_py = 0.0
        self.s_pp = 1.0

        self.adverse = 0.0   # in price units, per share
        self.calm = 0        # steps left in the protective regime
        self.shock_dir = 0

    # ---------- helpers ----------
    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-6) * self.tick, 6)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-6) * self.tick, 6)

    def _ok(self, x):
        try:
            return x is not None and math.isfinite(float(x)) and float(x) > 0
        except (TypeError, ValueError):
            return False

    def _update_vol(self, mid):
        t2 = self.tick * self.tick
        if not self.mids:
            self.var_fast = t2
            self.var_slow = t2
            self.ema_slow = mid
            return
        r2 = (mid - self.mids[-1]) ** 2
        self.var_fast += 0.1 * (r2 - self.var_fast)
        rate = max(0.01, 1.0 / (len(self.mids) + 5.0))
        if len(self.mids) > 50:
            r2 = min(r2, 16.0 * max(self.var_slow, 0.1 * t2))
        self.var_slow += rate * (r2 - self.var_slow)
        self.ema_slow += 0.02 * (mid - self.ema_slow)

    def _features(self, obs, mid, sd):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        b1 = float(bids[0][1]) if bids else 0.0
        a1 = float(asks[0][1]) if asks else 0.0
        bid_sum = float(sum(level[1] for level in bids[:5]))
        ask_sum = float(sum(level[1] for level in asks[:5]))
        imb1 = (b1 - a1) / (b1 + a1) if b1 + a1 > 0 else 0.0
        total = bid_sum + ask_sum
        imb5 = (bid_sum - ask_sum) / total if total > 0 else 0.0

        vols = list(obs.get("trade_volumes") or [])[-20:]
        num = 0.0
        den = 0.0
        weight = 1.0
        for v in reversed(vols):
            num += weight * float(v)
            den += weight * abs(float(v))
            weight *= 0.85
        flow = num / den if den > 0 else 0.0

        r1 = (mid - self.mids[-2]) / sd if len(self.mids) >= 2 else 0.0
        r5 = 0.0
        if len(self.mids) >= 6:
            r5 = (mid - self.mids[-6]) / (sd * 2.24)
        dev = (mid - self.ema_slow) / (sd * 5.0)
        x = np.array([imb1, imb5, flow, r1, r5, dev], dtype=float)
        return np.clip(x, -4.0, 4.0), imb1

    def _learn(self, mid):
        # self.mids already contains the current mid; feats/preds do not
        i = len(self.feats) - self.H
        if i < 0:
            return
        y = (mid - self.mids[i]) / self.tick
        lim = 6.0 * math.sqrt(self.var_slow * self.H) / self.tick + 1.0
        y = max(-lim, min(lim, y))
        x = self.feats[i]
        p = self.preds[i]

        self.s_py = 0.998 * self.s_py + p * y
        self.s_pp = 0.998 * self.s_pp + p * p

        self.A = 0.999 * self.A + np.outer(x, x) + 0.02 * np.eye(self.K)
        self.b = 0.999 * self.b + x * y
        self.n += 1
        if self.n % 5 == 0:
            self.w = np.linalg.solve(self.A, self.b)

        # markout of our own fills versus the fair value used when quoting
        d = self.dpos[i]
        if d != 0 and i >= 1:
            sign = 1.0 if d > 0 else -1.0
            loss = -sign * (mid - self.fairs[i - 1])
            cap = 10.0 * self.tick
            loss = max(-cap, min(cap, loss))
            self.adverse += 0.04 * (loss - self.adverse)
        else:
            self.adverse *= 0.999

    def _trim(self):
        if len(self.mids) > 400:
            cut = len(self.mids) - 100
            self.mids = self.mids[cut:]
            self.fairs = self.fairs[cut:]
            self.feats = self.feats[cut:]
            self.preds = self.preds[cut:]
            self.dpos = self.dpos[cut:]

    def _add(self, orders, room, side, price, qty):
        """Append a limit order, respecting the remaining room per side."""
        qty = int(min(qty, self.max_qty, room[side]))
        if qty <= 0 or price <= 0 or len(orders) >= self.max_orders:
            return 0
        orders.append({"side": side, "type": "limit",
                       "price": round(float(price), 6), "qty": qty})
        room[side] -= qty
        return qty

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._step(obs)
        except Exception:
            return []

    def _step(self, obs):
        tick = self.tick
        bb, ba = obs.get("best_bid"), obs.get("best_ask")
        if not (self._ok(bb) and self._ok(ba)):
            return []
        bb, ba = float(bb), float(ba)
        if ba <= bb:
            return []
        mid = 0.5 * (bb + ba)
        spread = ba - bb
        pos = int(obs.get("position", 0))

        self._update_vol(mid)
        self.mids.append(mid)
        self._learn(mid)

        sd_slow = max(math.sqrt(self.var_slow), 0.25 * tick)
        sd_fast = max(math.sqrt(self.var_fast), 0.25 * tick)

        x, imb1 = self._features(obs, mid, sd_slow)
        pred = float(np.dot(self.w, x))
        beta = max(0.0, min(1.0, self.s_py / (self.s_pp + 1e-9)))
        trust = self.n / (self.n + 200.0)
        prior = 0.25 * min(spread, 4.0 * tick) * imb1
        alpha = (1.0 - trust) * prior + trust * beta * pred * tick
        cap = 2.0 * sd_fast * math.sqrt(self.H) + tick
        alpha = max(-cap, min(cap, alpha))
        fair = mid + alpha

        self.feats.append(x)
        self.preds.append(pred)
        self.fairs.append(fair)
        self.dpos.append(pos - self.last_pos)
        self.last_pos = pos

        # abrupt move detection
        if len(self.mids) > 30:
            move = mid - self.mids[-1 - self.MOM]
            z = move / (sd_slow * math.sqrt(self.MOM))
            if abs(z) > 3.5 and abs(move) > 3.0 * tick:
                self.calm = 8
                self.shock_dir = 1 if z > 0 else -1
        shock = self.calm > 0
        if shock:
            self.calm -= 1
        shock_dir = self.shock_dir if shock else 0
        self._trim()

        orders = []
        room = {"buy": max(0, self.soft - pos),
                "sell": max(0, self.soft + pos)}
        cur = pos

        # cut inventory that is on the wrong side of an abrupt move
        if shock and cur * shock_dir < 0 and abs(cur) > 5:
            left = min(abs(cur), 2 * self.max_qty)
            while left > 0:
                if cur > 0:
                    done = self._add(orders, room, "sell",
                                     self._floor(bb - 2 * tick), left)
                else:
                    done = self._add(orders, room, "buy",
                                     self._ceil(ba + 2 * tick), left)
                if done <= 0:
                    break
                left -= done
            return orders

        # take liquidity only on a proven, clearly sufficient edge
        took = 0
        if self.n > 300 and beta > 0.5 and not shock:
            need = tick + 0.25 * sd_fast
            if fair - ba > need and cur < self.soft // 2:
                took = 1
                self._add(orders, room, "buy", ba, self.max_qty)
            elif bb - fair > need and cur > -(self.soft // 2):
                took = -1
                self._add(orders, room, "sell", bb, self.max_qty)

        # passive quotes
        gamma = max(2.0 * tick, 1.5 * sd_fast * math.sqrt(self.H), 0.5 * spread)
        res = fair - gamma * cur / float(self.max_pos)
        half = min(0.3 * spread, tick)
        half += max(0.0, min(self.adverse, 6.0 * tick))
        half += 0.5 * max(0.0, sd_fast - 1.5 * sd_slow)
        if shock:
            half += sd_fast

        # reducing inventory needs less edge than adding to it
        half_buy = half * (0.5 if cur < -10 else 1.0)
        half_sell = half * (0.5 if cur > 10 else 1.0)

        improve = tick if spread > 2.5 * tick else 0.0
        bid = min(self._floor(res - half_buy), self._floor(bb + improve),
                  self._floor(ba - tick))
        ask = max(self._ceil(res + half_sell), self._ceil(ba - improve),
                  self._ceil(bb + tick))
        if ask <= bid:
            ask = self._ceil(bid + tick)

        step = max(tick, self._ceil(0.7 * sd_fast))
        q = self.max_qty

        allow_buy = shock_dir >= 0 and took >= 0
        allow_sell = shock_dir <= 0 and took <= 0
        # always allow passive reduction of existing inventory
        if cur < 0 and took >= 0:
            allow_buy = True
        if cur > 0 and took <= 0:
            allow_sell = True

        if allow_buy:
            if cur < -2 * q:
                self._add(orders, room, "buy", bid, q)
            self._add(orders, room, "buy", bid, q)
            if not shock:
                self._add(orders, room, "buy", self._floor(bid - step), q)
                self._add(orders, room, "buy", self._floor(bid - 2 * step), q)
        if allow_sell:
            if cur > 2 * q:
                self._add(orders, room, "sell", ask, q)
            self._add(orders, room, "sell", ask, q)
            if not shock:
                self._add(orders, room, "sell", self._ceil(ask + step), q)
                self._add(orders, room, "sell", self._ceil(ask + 2 * step), q)

        return orders
