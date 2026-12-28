import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with an online-learned short-horizon signal,
    markout-based quote widening and protection against one-sided moves."""

    H = 5          # prediction / markout horizon in steps
    NF = 5         # number of features

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.soft_pos = 0.6 * self.max_pos
        self.n = 0
        self.mids = []
        self.feats = []
        self.preds = []
        self.fills = []            # (index, dpos, dcash)
        self.sigma = 2.0 * self.tick
        self.avg_spread = None
        self.ema_fast = None
        self.ema_slow = None

        # recursive least squares, strongly shrunk toward the prior
        self.w = np.array([0.15, 0.10, 0.0, 0.0, 0.0])
        self.P = np.eye(self.NF) * 0.02
        self.forget = 0.999
        self.skill_xy = 0.5
        self.skill_xx = 1.0

        self.extra_edge = 0.0
        self.last_pos = 0
        self.last_cash = None
        self.shock_until = -1
        self.shock_dir = 0

    # ---------- helpers ----------
    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-6) * self.tick, 6)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-6) * self.tick, 6)

    def _limit(self, side, price, qty):
        return {"side": side, "type": "limit",
                "price": float(round(price, 6)), "qty": int(qty)}

    def _features(self, obs, mid, bb, ba):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        qb = float(bids[0][1]) if len(bids) else 0.0
        qa = float(asks[0][1]) if len(asks) else 0.0
        top = (qb - qa) / (qb + qa) if qb + qa > 0 else 0.0

        db = sum(float(l[1]) / (i + 1.0) for i, l in enumerate(bids[:5]))
        da = sum(float(l[1]) / (i + 1.0) for i, l in enumerate(asks[:5]))
        deep = (db - da) / (db + da) if db + da > 0 else 0.0

        vols = list(obs.get("trade_volumes") or [])[-20:]
        num, den, wt = 0.0, 0.0, 1.0
        for v in reversed(vols):
            num += wt * float(v)
            den += wt * abs(float(v))
            wt *= 0.88
        flow = num / den if den > 0 else 0.0

        s = max(self.sigma, 0.1 * self.tick)
        k = min(5, len(self.mids) - 1)
        mom = (mid - self.mids[-1 - k]) / (s * math.sqrt(5.0)) if k > 0 else 0.0
        dev = (self.ema_fast - self.ema_slow) / (s * 5.0)
        return np.array([top, deep, flow,
                         math.tanh(0.5 * mom), math.tanh(0.5 * dev)])

    def _learn(self, mid):
        i = len(self.mids) - 1 - self.H
        if i < 0 or i >= len(self.feats):
            return
        x = self.feats[i]
        s = max(self.sigma, 0.1 * self.tick)
        y = max(-5.0, min(5.0, (mid - self.mids[i]) / s))

        p = self.preds[i]
        self.skill_xy = 0.995 * self.skill_xy + 0.005 * p * y
        self.skill_xx = 0.995 * self.skill_xx + 0.005 * p * p

        Px = self.P @ x
        g = Px / (self.forget + float(x @ Px))
        self.w = self.w + g * (y - float(self.w @ x))
        P = (self.P - np.outer(g, Px)) / self.forget
        P = 0.5 * (P + P.T)
        tr = float(np.trace(P))
        if tr > 0.5:
            P *= 0.5 / tr
        self.P = P

    def _markouts(self, mid, pos, cash):
        if self.last_cash is not None:
            dpos = pos - self.last_pos
            dcash = cash - self.last_cash
            if dpos != 0 or abs(dcash) > 1e-9:
                self.fills.append((self.n, dpos, dcash))
        self.last_pos = pos
        self.last_cash = cash

        while self.fills and self.n - self.fills[0][0] >= self.H:
            _, dpos, dcash = self.fills.pop(0)
            pnl = dcash + dpos * mid
            if pnl < 0:
                self.extra_edge += 0.10 * self.tick
            else:
                self.extra_edge -= 0.08 * self.tick
            self.extra_edge = max(0.0, min(4.0 * self.tick, self.extra_edge))

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._step(obs)
        except Exception:
            return []

    def _step(self, obs):
        bb, ba, mid = obs.get("best_bid"), obs.get("best_ask"), obs.get("mid")
        if bb is None or ba is None or mid is None:
            return []
        bb, ba, mid = float(bb), float(ba), float(mid)
        if not (math.isfinite(bb) and math.isfinite(ba) and math.isfinite(mid)):
            return []
        if bb <= 0 or ba <= bb:
            return []

        tick = self.tick
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        spread = ba - bb
        self.n += 1

        # --- state updates ---
        if self.mids:
            d = abs(mid - self.mids[-1])
            d = min(d, 4.0 * self.sigma + tick)
            a = 0.05 if self.n < 100 else 0.02
            var = (1 - a) * self.sigma ** 2 + a * d * d
            self.sigma = max(0.1 * tick, math.sqrt(var))
            self.ema_fast += 0.15 * (mid - self.ema_fast)
            self.ema_slow += 0.02 * (mid - self.ema_slow)
            self.avg_spread += 0.02 * (min(spread, 5 * self.avg_spread)
                                       - self.avg_spread)
        else:
            self.ema_fast = mid
            self.ema_slow = mid
            self.avg_spread = spread

        self.mids.append(mid)
        self._markouts(mid, pos, cash)
        self._learn(mid)

        x = self._features(obs, mid, bb, ba)
        pred = max(-2.5, min(2.5, float(self.w @ x)))
        self.feats.append(x)
        self.preds.append(pred)
        if len(self.mids) > 400:
            self.mids = self.mids[-100:]
            self.feats = self.feats[-100:]
            self.preds = self.preds[-100:]

        skill = self.skill_xy / max(self.skill_xx, 1e-6)
        skill = max(0.0, min(1.0, skill))
        alpha = skill * pred * self.sigma

        # --- shock detection ---
        k = min(10, len(self.mids) - 1)
        if k >= 3 and self.n > 20:
            move = mid - self.mids[-1 - k]
            limit = max(4.0 * self.sigma * math.sqrt(k),
                        2.5 * self.avg_spread, 4.0 * tick)
            if abs(move) > limit:
                self.shock_dir = 1 if move > 0 else -1
                self.shock_until = self.n + 8
        shock = self.shock_dir if self.n <= self.shock_until else 0

        orders = []
        buy_room = max(0, self.max_pos - pos)
        sell_room = max(0, self.max_pos + pos)

        # --- cut inventory that is on the wrong side of a shock ---
        if shock != 0 and pos * shock < 0 and abs(pos) > 10:
            left = abs(pos) - 10
            for _ in range(2):
                q = min(self.max_qty, left)
                if q <= 0:
                    break
                if pos > 0:
                    orders.append(self._limit("sell", bb - 2 * tick, q))
                else:
                    orders.append(self._limit("buy", ba + 2 * tick, q))
                left -= q
            return orders[:self.max_orders]

        # --- take liquidity only when the learned signal pays for the spread ---
        if self.n > 200 and shock == 0 and skill > 0.3:
            hurdle = 0.5 * spread + 0.5 * tick + 0.25 * self.sigma
            cap = 0.4 * self.max_pos
            if alpha > hurdle and pos < cap:
                q = min(self.max_qty, int(cap - pos), buy_room)
                if q > 0:
                    return [self._limit("buy", ba, q)]
            if alpha < -hurdle and pos > -cap:
                q = min(self.max_qty, int(cap + pos), sell_room)
                if q > 0:
                    return [self._limit("sell", bb, q)]

        # --- passive quoting around a reservation price ---
        inv = pos / float(self.max_pos)
        skew = inv * (0.8 * self.avg_spread + 2.0 * self.sigma + tick)
        res = mid + alpha - skew
        edge = 0.5 * tick + 0.25 * self.sigma + self.extra_edge
        if shock != 0:
            edge += self.sigma + 0.5 * self.avg_spread

        bid = min(self._floor(res - edge), bb + tick, ba - tick)
        ask = max(self._ceil(res + edge), ba - tick, bb + tick)
        bid, ask = self._floor(bid), self._ceil(ask)
        if ask <= bid:
            if pos > 0:
                bid = self._floor(ask - tick)
            else:
                ask = self._ceil(bid + tick)

        quote_buy = not (shock < 0 and pos >= 0)
        quote_sell = not (shock > 0 and pos <= 0)
        if pos >= self.soft_pos:
            quote_buy = False
        if pos <= -self.soft_pos:
            quote_sell = False

        step = max(tick, self._floor(0.5 * self.sigma))
        levels = 3 if shock == 0 else 1
        buy_scale = max(0.2, min(1.0, 1.0 - pos / self.soft_pos))
        sell_scale = max(0.2, min(1.0, 1.0 + pos / self.soft_pos))

        for lv in range(levels):
            if quote_buy and buy_room > 0:
                q = min(self.max_qty, buy_room,
                        max(1, int(round(self.max_qty * buy_scale))))
                price = self._floor(bid - lv * step)
                if q > 0 and price > 0:
                    orders.append(self._limit("buy", price, q))
                    buy_room -= q
            if quote_sell and sell_room > 0:
                q = min(self.max_qty, sell_room,
                        max(1, int(round(self.max_qty * sell_scale))))
                price = self._ceil(ask + lv * step)
                if q > 0:
                    orders.append(self._limit("sell", price, q))
                    sell_room -= q

        return orders[:self.max_orders]
