# Strategy: Adaptive autocorrelation-regime trader that estimates the rolling lag-5 autocorrelation of non-overlapping 5-step mid returns, follows or fades the latest 5-step move depending on that sign, residualizes the signal against the slow 240-step price z-score so it carries no slow mean-reversion exposure, and steers toward the resulting target with improving limits, market orders on large gaps and small forced trades to stay active.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.cap = 600
        self.H = 5            # return horizon
        self.L = 150          # autocorrelation estimation window
        self.sig_hist = []
        self.z_hist = []
        self.hcap = 300
        self.last_pos = 0
        self.idle = 0
        self.last_mid = None
        self.flip = 1

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        mid = obs.get("mid", None)
        if mid is None or not np.isfinite(mid) or mid <= 0:
            mid = self.last_mid
        if mid is None:
            return []
        mid = float(mid)
        self.last_mid = mid

        pos = int(obs.get("position", 0))
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        self.mids.append(mid)
        if len(self.mids) > self.cap:
            self.mids = self.mids[-self.cap:]
        n = len(self.mids)

        bb = obs.get("best_bid", None)
        ba = obs.get("best_ask", None)
        have_book = (bb is not None and ba is not None and np.isfinite(bb)
                     and np.isfinite(ba) and bb > 0 and ba > 0 and ba > bb)

        orders = []

        def add(side, typ, qty, price=None):
            qty = int(min(self.max_qty, max(0, qty)))
            if qty <= 0 or len(orders) >= self.max_orders:
                return
            if side == "buy" and pos >= self.max_pos:
                return
            if side == "sell" and pos <= -self.max_pos:
                return
            o = {"side": side, "type": typ, "qty": qty}
            if typ == "limit":
                o["price"] = self._rp(price)
            orders.append(o)

        H = self.H
        if n < 4 * H + 12:
            # warm-up: tiny alternating activity
            if self.idle >= 2:
                if pos > 0:
                    add("sell", "market", 1)
                elif pos < 0:
                    add("buy", "market", 1)
                else:
                    self.flip = -self.flip
                    add("buy" if self.flip > 0 else "sell", "market", 1)
            return orders

        arr = np.asarray(self.mids, dtype=float)
        r = arr[H:] - arr[:-H]                      # overlapping H-step returns
        m = min(len(r) - H, self.L)
        y = r[-m:]
        x = r[-m - H:-H]                            # same series lagged by H (non-overlapping)
        sx = float(np.std(x))
        sy = float(np.std(y))
        if sx > 1e-12 and sy > 1e-12:
            rho = float(np.mean((x - x.mean()) * (y - y.mean())) / (sx * sy))
        else:
            rho = 0.0
        rho *= m / (m + 30.0)                       # shrink when little data
        sig = float(np.std(r[-self.L:])) + self.tick
        last_r = 0.7 * float(r[-1]) + 0.3 * float(r[-2])
        mom = max(-2.0, min(2.0, last_r / sig)) / 2.0
        raw = math.tanh(3.0 * rho) * mom

        # slow 240-step z-score (factor to be stripped out)
        win = arr[-240:]
        sd = float(np.std(win))
        z = (mid - float(np.mean(win))) / sd if sd > 1e-12 else 0.0
        z = max(-4.0, min(4.0, z))

        self.sig_hist.append(raw)
        self.z_hist.append(z)
        if len(self.sig_hist) > self.hcap:
            self.sig_hist = self.sig_hist[-self.hcap:]
            self.z_hist = self.z_hist[-self.hcap:]

        res = raw
        if len(self.sig_hist) >= 40:
            sh = np.asarray(self.sig_hist)
            zh = np.asarray(self.z_hist)
            zc = zh - zh.mean()
            vz = float(np.mean(zc * zc))
            if vz > 1e-9:
                beta = float(np.mean((sh - sh.mean()) * zc)) / vz
                res = raw - beta * z
        res = max(-1.0, min(1.0, res))

        target = int(round(res * self.max_pos * 0.8))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos
        side = "buy" if diff > 0 else "sell"
        absd = abs(diff)

        if absd > 0:
            mq = 0
            if absd >= 20:
                mq = min(absd // 2, 2 * self.max_qty)
            elif absd >= 8 or self.idle >= 2:
                mq = min(absd, max(2, absd // 3))
            rem = mq
            while rem > 0 and len(orders) < self.max_orders:
                q = min(rem, self.max_qty)
                add(side, "market", q)
                rem -= q
            rem = absd - mq
            if rem > 0:
                if have_book:
                    spread = ba - bb
                    if side == "buy":
                        px = bb + self.tick if spread > 1.5 * self.tick else bb
                    else:
                        px = ba - self.tick if spread > 1.5 * self.tick else ba
                else:
                    px = mid
                while rem > 0 and len(orders) < self.max_orders:
                    q = min(rem, self.max_qty)
                    add(side, "limit", q, px)
                    rem -= q
        else:
            if self.idle >= 2:
                # nudge in the direction implied by the current regime signal
                if raw > 0:
                    add("buy", "market", 1)
                elif raw < 0:
                    add("sell", "market", 1)
                elif pos != 0:
                    add("sell" if pos > 0 else "buy", "market", 1)
                else:
                    self.flip = -self.flip
                    add("buy" if self.flip > 0 else "sell", "market", 1)
            elif have_book:
                add("buy", "limit", 1, bb)
                add("sell", "limit", 1, ba)

        return orders
