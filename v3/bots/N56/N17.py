import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with an online-learned short-term signal,
    markout-based quote widening and trend/shock protection."""

    H = 5          # prediction / markout horizon in steps
    NF = 6         # number of signal features
    WARMUP = 150   # samples before the learned signal is used

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.feats = []
        self.preds = []
        self.ema = None
        self.var_slow = None
        self.var_fast = None

        self.A = np.zeros((self.NF, self.NF))
        self.b = np.zeros(self.NF)
        self.w = np.zeros(self.NF)
        self.n = 0
        self.spy = 0.0
        self.spp = 0.0

        self.last_pos = None
        self.last_cash = None
        self.fills = []      # (step index, position change, cash change)
        self.markout = 0.0
        self.widen = 0.0
        self.t = 0

    # ---------- helpers ----------

    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-6) * self.tick, 6)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-6) * self.tick, 6)

    @staticmethod
    def _clip(x, lo, hi):
        return max(lo, min(hi, x))

    def _update_vol(self, mid, half):
        if self.var_slow is None:
            v = max(0.5 * half, 0.5 * self.tick) ** 2
            self.var_slow = v
            self.var_fast = v
            self.ema = mid
            return
        d2 = (mid - self.mids[-1]) ** 2
        # Cap the slow estimate's input so that one jump does not dominate it.
        capped = min(d2, 25.0 * self.var_slow + self.tick ** 2)
        self.var_slow += 0.01 * (capped - self.var_slow)
        self.var_fast += 0.15 * (d2 - self.var_fast)
        self.ema += 0.05 * (mid - self.ema)

    def _features(self, obs, mid, half, sig):
        bids, asks = obs["bids"], obs["asks"]
        bq, aq = float(bids[0][1]), float(asks[0][1])
        top = (bq - aq) / max(bq + aq, 1e-9)

        sb = sum(float(q) / (i + 1.0) for i, (_, q) in enumerate(bids))
        sa = sum(float(q) / (i + 1.0) for i, (_, q) in enumerate(asks))
        depth = (sb - sa) / max(sb + sa, 1e-9)

        r1 = (mid - self.mids[-1]) / sig if self.mids else 0.0
        r5 = 0.0
        if len(self.mids) >= 5:
            r5 = (mid - self.mids[-5]) / (sig * math.sqrt(5.0))
        dev = (mid - self.ema) / (sig * math.sqrt(20.0))

        vols = list(obs.get("trade_volumes") or [])[-10:]
        total = sum(abs(v) for v in vols)
        flow = sum(vols) / total if total > 0 else 0.0

        return np.array([
            top,
            depth,
            self._clip(r1, -4.0, 4.0),
            self._clip(r5, -4.0, 4.0),
            self._clip(dev, -4.0, 4.0),
            flow,
        ], dtype=float)

    def _learn(self, mid, sig):
        if len(self.feats) < self.H:
            return
        x = self.feats[-self.H]
        p = self.preds[-self.H]
        y = self._clip((mid - self.mids[-self.H]) / sig, -6.0, 6.0)

        lam = 0.999
        self.A = lam * self.A + np.outer(x, x)
        self.b = lam * self.b + x * y
        self.n += 1

        # Out-of-sample skill of predictions made earlier.
        if self.n > 50:
            self.spy = 0.995 * self.spy + p * y
            self.spp = 0.995 * self.spp + p * p

        if self.n % 10 == 0:
            self.w = np.linalg.solve(self.A + 20.0 * np.eye(self.NF), self.b)

    def _track_fills(self, pos, cash, mid):
        if self.last_pos is not None:
            dp = pos - self.last_pos
            if dp != 0:
                self.fills.append((self.t, dp, cash - self.last_cash))
        self.last_pos = pos
        self.last_cash = cash

        while self.fills and self.t - self.fills[0][0] >= self.H:
            _, dp, dc = self.fills.pop(0)
            m = (dc + dp * mid) / abs(dp)
            m = self._clip(m, -20 * self.tick, 20 * self.tick)
            self.markout += 0.05 * (m - self.markout)
            if self.markout < 0:
                self.widen += 0.10 * self.tick
            else:
                self.widen -= 0.10 * self.tick
            self.widen = self._clip(self.widen, 0.0, 5 * self.tick)
        # Slow decay so that quoting resumes after a bad period.
        self.widen *= 0.998

    # ---------- main ----------

    def on_tick(self, obs: dict) -> list[dict]:
        try:
            return self._step(obs)
        except Exception:
            return []

    def _step(self, obs):
        bids, asks = obs.get("bids"), obs.get("asks")
        if not bids or not asks:
            return []

        tick = self.tick
        bb, ba = float(bids[0][0]), float(asks[0][0])
        mid = 0.5 * (bb + ba)
        if not math.isfinite(mid) or ba <= bb:
            return []
        spread = ba - bb
        half = 0.5 * spread
        pos = int(obs["position"])
        cash = float(obs["cash"])

        self.t += 1
        self._update_vol(mid, half)
        sig = max(math.sqrt(self.var_slow), 0.2 * tick)
        sig_fast = max(math.sqrt(self.var_fast), 0.2 * tick)

        self._track_fills(pos, cash, mid)
        self._learn(mid, sig)

        x = self._features(obs, mid, half, sig)
        pred = float(np.dot(self.w, x))
        skill = self._clip(self.spy / (self.spp + 5.0), 0.0, 1.0)

        learned = self.n >= self.WARMUP
        if learned:
            alpha = sig * skill * pred
        else:
            alpha = 0.2 * half * float(x[0])
        cap = 3.0 * max(half, sig)
        alpha = self._clip(alpha, -cap, cap)

        # Trend score over the last 10 steps.
        z = 0.0
        if len(self.mids) >= 30:
            z = (mid - self.mids[-10]) / (
                max(sig, 0.5 * tick) * math.sqrt(10.0))

        self.mids.append(mid)
        self.feats.append(x)
        self.preds.append(pred)
        if len(self.mids) > 200:
            self.mids = self.mids[-100:]
            self.feats = self.feats[-100:]
            self.preds = self.preds[-100:]

        shock = sig_fast > 3.0 * sig
        soft = int((0.3 if shock else 0.6) * self.max_pos)

        orders = []

        # 1) Cut inventory that is on the wrong side of a violent move.
        if abs(z) > 3.5 and pos * z < 0 and abs(pos) > 0.2 * self.max_pos:
            side = "sell" if pos > 0 else "buy"
            left = min(abs(pos), 2 * self.max_qty)
            while left > 0 and len(orders) < self.max_orders:
                q = min(left, self.max_qty)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                left -= q
            return orders

        # 2) Take liquidity only when the proven signal pays for the spread.
        take = 0
        if learned and skill > 0.4 and not shock:
            need = half + max(tick, 0.25 * sig)
            if alpha > need and pos < soft:
                q = min(self.max_qty, soft - pos, int(asks[0][1]))
                if q > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(ba, 6), "qty": int(q)})
                    take = q
            elif alpha < -need and pos > -soft:
                q = min(self.max_qty, soft + pos, int(bids[0][1]))
                if q > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(bb, 6), "qty": int(q)})
                    take = -q

        # 3) Passive quotes around an inventory-adjusted fair value.
        skew = 1.5 * max(half, 1.5 * sig, tick)
        res = mid + alpha - skew * pos / float(self.max_pos)
        base = max(0.5 * tick, 0.3 * max(sig, sig_fast)) + self.widen
        bid_edge = 0.5 * base if pos < 0 else base
        ask_edge = 0.5 * base if pos > 0 else base

        improve = tick if spread > 2.5 * tick else 0.0
        bid_px = min(self._floor(res - bid_edge), bb + improve, ba - tick)
        ask_px = max(self._ceil(res + ask_edge), ba - improve, bb + tick)

        allow_buy = take >= 0
        allow_sell = take <= 0
        # Do not add inventory against a strong move.
        if z < -2.5 and pos >= 0:
            allow_buy = False
        if z > 2.5 and pos <= 0:
            allow_sell = False

        buy_room = max(0, soft - pos - max(take, 0))
        sell_room = max(0, soft + pos - max(-take, 0))

        step = max(tick, self._floor(0.5 * max(sig_fast, half)))
        for k in range(3):
            if allow_buy and buy_room > 0 and len(orders) < self.max_orders:
                q = min(self.max_qty, buy_room)
                price = round(self._floor(bid_px - k * step), 6)
                if price > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": price, "qty": int(q)})
                    buy_room -= q
            if allow_sell and sell_room > 0 and len(orders) < self.max_orders:
                q = min(self.max_qty, sell_room)
                price = round(self._ceil(ask_px + k * step), 6)
                orders.append({"side": "sell", "type": "limit",
                               "price": price, "qty": int(q)})
                sell_room -= q

        return orders[:self.max_orders]
