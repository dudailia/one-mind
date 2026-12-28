import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with an online-learned short-horizon signal.

    - Quotes both sides around a fair value skewed against inventory.
    - Learns a short-term forecast online; it is shrunk toward zero unless it
      has shown out-of-sample skill in this session.
    - Widens quotes when its own fills show adverse selection.
    - Stops quoting into fast one-way moves and cuts adverse inventory.
    """

    H = 10          # forecast horizon (steps)
    MARKOUT = 5     # fill evaluation horizon (steps)
    NF = 5          # number of features

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.soft = max(self.max_qty, int(0.6 * self.max_pos))

        self.n = 0
        self.mids = []
        self.var_fast = (1.0 * self.tick) ** 2
        self.var_slow = (1.0 * self.tick) ** 2
        self.ema_fast = None
        self.ema_slow = None
        self.avg_spread = None

        # recursive least squares state
        self.w = np.zeros(self.NF)
        self.P = np.eye(self.NF) * 0.05
        self.pending = []
        self.samples = 0
        self.s_pr = 0.0
        self.s_pp = 1e-6

        # fill quality tracking
        self.prev_pos = 0
        self.prev_cash = None
        self.took_last = False
        self.fills = []
        self.extra = 0.0

        # stress state
        self.stress_dir = 0
        self.stress_left = 0

    # ---------- helpers ----------
    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-6) * self.tick, 6)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-6) * self.tick, 6)

    def _learn(self, mid):
        while self.pending and self.n - self.pending[0][0] >= self.H:
            _, x, m0, sig0, pred = self.pending.pop(0)
            y = max(-10.0, min(10.0, (mid - m0) / sig0))
            # out-of-sample skill, using the forecast made at that time
            self.s_pr = 0.995 * self.s_pr + 0.005 * pred * y
            self.s_pp = 0.995 * self.s_pp + 0.005 * pred * pred
            lam = 0.999
            Px = self.P @ x
            k = Px / (lam + float(x @ Px))
            self.w = self.w + k * (y - float(self.w @ x))
            self.P = (self.P - np.outer(k, Px)) / lam
            self.P = 0.5 * (self.P + self.P.T)
            tr = float(np.trace(self.P))
            if tr > 1.0:
                self.P = self.P / tr
            if not np.all(np.isfinite(self.w)) or not np.all(np.isfinite(self.P)):
                self.w = np.zeros(self.NF)
                self.P = np.eye(self.NF) * 0.05
            self.samples += 1

    def _track_fills(self, mid, pos, cash, sigma):
        if self.prev_cash is not None:
            dpos = pos - self.prev_pos
            if dpos != 0 and not self.took_last:
                price = -(cash - self.prev_cash) / dpos
                if abs(price - mid) < 0.2 * mid:
                    self.fills.append((self.n, price, 1 if dpos > 0 else -1))
        self.prev_pos = pos
        self.prev_cash = cash

        while self.fills and self.n - self.fills[0][0] >= self.MARKOUT:
            _, price, side = self.fills.pop(0)
            if (mid - price) * side < 0:
                self.extra += 0.15 * self.tick
            else:
                self.extra -= 0.12 * self.tick
        cap = max(4.0 * self.tick, 1.5 * sigma)
        self.extra = max(0.0, min(cap, self.extra))

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        mid = obs.get("mid")
        pos = int(obs.get("position", 0) or 0)
        cash = float(obs.get("cash", 0.0) or 0.0)

        if not bids or not asks or mid is None or not math.isfinite(mid):
            return []

        mid = float(mid)
        tick = self.tick
        bb = float(bids[0][0])
        ba = float(asks[0][0])
        spread = max(tick, ba - bb)
        self.n += 1

        # ----- statistics -----
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
            self.avg_spread = spread
        ret = mid - self.mids[-1] if self.mids else 0.0
        self.mids.append(mid)
        if len(self.mids) > 200:
            del self.mids[:100]

        if self.n > 1:
            self.var_fast += 0.10 * (ret * ret - self.var_fast)
            clipped = min(ret * ret, 9.0 * self.var_slow)
            rate = max(0.005, 1.0 / (self.n + 5.0))
            self.var_slow += rate * (clipped - self.var_slow)
        floor_var = (0.3 * tick) ** 2
        self.var_slow = max(self.var_slow, floor_var)
        sig_slow = math.sqrt(self.var_slow)
        sigma = math.sqrt(max(self.var_fast, self.var_slow))

        self.ema_fast += 0.15 * (mid - self.ema_fast)
        self.ema_slow += 0.02 * (mid - self.ema_slow)
        self.avg_spread += 0.02 * (min(spread, 5.0 * self.avg_spread) - self.avg_spread)

        self._learn(mid)
        self._track_fills(mid, pos, cash, sigma)

        # ----- features -----
        bq = sum(float(q) / (i + 1.0) for i, (_, q) in enumerate(bids[:3]))
        aq = sum(float(q) / (i + 1.0) for i, (_, q) in enumerate(asks[:3]))
        imb = (bq - aq) / (bq + aq) if bq + aq > 0 else 0.0

        vols = [float(v) for v in (obs.get("trade_volumes") or [])[-12:]]
        gross = sum(abs(v) for v in vols)
        flow = sum(vols) / gross if gross > 0 else 0.0

        def clip(v, c=4.0):
            return max(-c, min(c, v))

        x = np.array([
            imb,
            flow,
            clip(ret / sigma),
            clip((mid - self.ema_fast) / (2.0 * sigma)),
            clip((mid - self.ema_slow) / (5.0 * sigma)),
        ])
        raw = clip(float(self.w @ x), 5.0)
        self.pending.append((self.n, x, mid, sigma, raw))

        trust = 0.0
        if self.samples > 100:
            trust = max(0.0, min(1.0, self.s_pr / (self.s_pp + 1e-3)))
        alpha = trust * raw * sigma
        if self.samples <= 100:
            alpha = 0.15 * imb * spread

        # ----- stress detection -----
        look = min(10, len(self.mids) - 1)
        if self.n > 30 and look > 0:
            move = mid - self.mids[-1 - look]
            z = move / (sig_slow * math.sqrt(look))
            if abs(z) > 4.0 and abs(move) > 4.0 * tick:
                self.stress_dir = 1 if move > 0 else -1
                self.stress_left = 8
            elif self.stress_left > 0:
                self.stress_left -= 1
                if self.stress_left == 0:
                    self.stress_dir = 0

        orders = []
        self.took_last = False
        buy_room = max(0, self.soft - pos)
        sell_room = max(0, self.soft + pos)

        # ----- cut inventory that is on the wrong side of a fast move -----
        if self.stress_dir != 0 and pos * self.stress_dir < 0:
            if spread <= 3.0 * self.avg_spread + tick:
                qty = min(self.max_qty, abs(pos))
                if pos > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._floor(bb - 2 * tick), "qty": qty})
                else:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._ceil(ba + 2 * tick), "qty": qty})
                self.took_last = True
                return orders

        # ----- cross the spread only on a proven, large enough signal -----
        if self.samples > 200 and trust > 0.4:
            hurdle = 0.5 * spread + 0.5 * tick + 0.3 * sigma
            if alpha > hurdle and buy_room > 0 and self.stress_dir >= 0:
                qty = int(min(self.max_qty, buy_room, max(1, int(asks[0][1]))))
                orders.append({"side": "buy", "type": "limit",
                               "price": self._ceil(ba), "qty": qty})
                self.took_last = True
                return orders
            if alpha < -hurdle and sell_room > 0 and self.stress_dir <= 0:
                qty = int(min(self.max_qty, sell_room, max(1, int(bids[0][1]))))
                orders.append({"side": "sell", "type": "limit",
                               "price": self._floor(bb), "qty": qty})
                self.took_last = True
                return orders

        # ----- passive quotes -----
        inv = pos / float(self.soft)
        skew = inv * max(0.75 * spread, 1.5 * sigma, tick)
        center = mid + alpha - skew
        edge = max(0.5 * tick, 0.35 * sigma) + self.extra
        if self.stress_dir != 0:
            edge += sigma

        improve = tick if spread > 2.5 * tick else 0.0
        bid = min(self._floor(center - edge), self._floor(bb + improve))
        ask = max(self._ceil(center + edge), self._ceil(ba - improve))
        bid = min(bid, self._floor(ba - tick))
        ask = max(ask, self._ceil(bb + tick))

        # in a fast move, only quote the side that is not being run over,
        # unless the order reduces an existing position
        if self.stress_dir < 0:
            buy_room = min(buy_room, max(0, -pos))
        elif self.stress_dir > 0:
            sell_room = min(sell_room, max(0, pos))

        step = max(tick, self._ceil(0.5 * sigma))
        levels = 2 if self.stress_dir == 0 else 1
        for i in range(levels):
            qb = int(min(self.max_qty, buy_room))
            pb = self._floor(bid - i * step)
            if qb > 0 and pb > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": pb, "qty": qb})
                buy_room -= qb
            qs = int(min(self.max_qty, sell_room))
            if qs > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._ceil(ask + i * step), "qty": qs})
                sell_room -= qs

        return orders[:self.max_orders]
