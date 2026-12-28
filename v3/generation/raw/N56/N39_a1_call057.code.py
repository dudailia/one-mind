import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with an online-calibrated short-term signal."""

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.soft_pos = max(1, int(0.8 * self.max_pos))

        self.h = 5              # prediction / markout horizon in steps
        self.n = 0
        self.mids = []
        self.var_fast = None
        self.var_slow = None
        self.ema = None

        # Recursive least squares model of the future mid move
        self.k = 5
        self.w = np.zeros(self.k)
        self.P = np.eye(self.k) / 50.0
        self.lam = 0.9995
        self.pending = []       # (step index, features, prediction, sigma, mid)
        self.samples = 0
        self.s_py = 0.0
        self.s_pp = 1e-6

        # Adverse selection tracking
        self.adverse = 0.0
        self.fills = []         # (step index, sign, reference mid)
        self.last_pos = 0
        self.took = False

    def _down(self, x):
        return round(math.floor(x / self.tick + 1e-6) * self.tick, 6)

    def _up(self, x):
        return round(math.ceil(x / self.tick - 1e-6) * self.tick, 6)

    def _learn(self, mid):
        while self.pending and self.n - self.pending[0][0] >= self.h:
            _, x, pred, sig, m0 = self.pending.pop(0)
            y = max(-6.0, min(6.0, (mid - m0) / sig))
            # Out-of-sample calibration of earlier predictions
            self.s_py = 0.995 * self.s_py + 0.005 * pred * y
            self.s_pp = 0.995 * self.s_pp + 0.005 * pred * pred
            Px = self.P.dot(x)
            gain = Px / (self.lam + float(x.dot(Px)))
            self.w = self.w + gain * (y - float(self.w.dot(x)))
            self.P = (self.P - np.outer(gain, Px)) / self.lam
            self.P = 0.5 * (self.P + self.P.T)
            if float(np.trace(self.P)) > 10.0 or not np.all(np.isfinite(self.w)):
                self.P = np.eye(self.k) / 50.0
                if not np.all(np.isfinite(self.w)):
                    self.w = np.zeros(self.k)
            self.samples += 1

    def on_tick(self, obs: dict) -> list:
        bids = obs.get("bids")
        asks = obs.get("asks")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not bids or not asks or bb is None or ba is None:
            return []
        bb = float(bb)
        ba = float(ba)
        if not (math.isfinite(bb) and math.isfinite(ba)) or ba <= bb:
            return []

        tick = self.tick
        mid = 0.5 * (bb + ba)
        spread = ba - bb
        q = int(obs.get("position", 0))
        self.n += 1

        # ---------- volatility ----------
        if self.var_slow is None:
            v0 = max(0.5 * tick, 0.25 * spread) ** 2
            self.var_fast = v0
            self.var_slow = v0
            self.ema = mid
            ret = 0.0
        else:
            ret = mid - self.mids[-1]
            self.var_fast += 0.2 * (ret * ret - self.var_fast)
            self.var_slow += 0.02 * (ret * ret - self.var_slow)
            self.ema += 0.05 * (mid - self.ema)
        floor_sig = 0.25 * tick
        sig_slow = max(floor_sig, math.sqrt(self.var_slow))
        sigma = max(sig_slow, math.sqrt(self.var_fast))

        # ---------- adverse selection from our own fills ----------
        dq = q - self.last_pos
        if dq != 0 and not self.took and self.mids:
            self.fills.append((self.n - 1, 1 if dq > 0 else -1, self.mids[-1]))
        self.last_pos = q
        self.adverse *= 0.998
        while self.fills and self.n - self.fills[0][0] >= self.h:
            _, sgn, ref = self.fills.pop(0)
            loss = -sgn * (mid - ref)
            cap = 3.0 * spread + 4.0 * sigma
            loss = max(-cap, min(cap, loss))
            self.adverse += 0.05 * (loss - self.adverse)

        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-100:]

        # ---------- signal ----------
        self._learn(mid)

        b1 = float(bids[0][1])
        a1 = float(asks[0][1])
        imb1 = (b1 - a1) / max(1e-9, b1 + a1)
        bd = sum(float(l[1]) for l in bids)
        ad = sum(float(l[1]) for l in asks)
        imb5 = (bd - ad) / max(1e-9, bd + ad)
        vols = [float(v) for v in (obs.get("trade_volumes") or [])[-10:]]
        gross = sum(abs(v) for v in vols)
        flow = sum(vols) / gross if gross > 0 else 0.0
        x = np.array([
            imb1,
            imb5,
            flow,
            max(-3.0, min(3.0, ret / sigma)),
            max(-3.0, min(3.0, (mid - self.ema) / (sigma * 4.5))),
        ])
        pred = max(-3.0, min(3.0, float(self.w.dot(x))))
        self.pending.append((self.n, x, pred, sigma, mid))

        prior = 0.1 * spread * imb1
        if self.samples > 150:
            trust = max(0.0, min(1.0, self.s_py / max(1e-6, self.s_pp)))
            alpha = trust * pred * sigma
        else:
            alpha = prior

        # ---------- reservation price and required edge ----------
        frac = q / float(self.max_pos)
        skew = frac * max(2.0 * tick, 0.5 * spread + 2.0 * sigma)
        res = mid + alpha - skew
        edge = max(0.5 * tick, 0.25 * sigma, self.adverse + 0.25 * tick)

        # ---------- abrupt move protection ----------
        block_buy = False
        block_sell = False
        if len(self.mids) > 30:
            move = mid - self.mids[-6]
            limit = max(4.0 * tick, 4.0 * sig_slow * math.sqrt(5.0))
            if move < -limit and q >= 0:
                block_buy = True
            elif move > limit and q <= 0:
                block_sell = True

        buy_room = max(0, self.soft_pos - q)
        sell_room = max(0, self.soft_pos + q)
        orders = []
        self.took = False

        # ---------- take liquidity only when the edge pays for it ----------
        hurdle = 0.5 * spread + 0.5 * tick + 0.25 * sigma
        ready = self.samples > 200
        heavy = 0.7 * self.max_pos
        want_buy = ready and alpha > hurdle and res > ba
        want_sell = ready and alpha < -hurdle and res < bb
        if q < -heavy and alpha > 0 and res > ba:
            want_buy = True
        if q > heavy and alpha < 0 and res < bb:
            want_sell = True

        if want_buy and buy_room > 0 and not block_buy:
            size = int(min(self.max_qty, buy_room, max(1, int(a1))))
            orders.append({"side": "buy", "type": "limit",
                           "price": round(ba, 6), "qty": size})
            buy_room -= size
            block_sell = True
            self.took = True
        elif want_sell and sell_room > 0 and not block_sell:
            size = int(min(self.max_qty, sell_room, max(1, int(b1))))
            orders.append({"side": "sell", "type": "limit",
                           "price": round(bb, 6), "qty": size})
            sell_room -= size
            block_buy = True
            self.took = True

        # ---------- passive quotes ----------
        bid = self._down(min(res - edge, bb + tick, ba - tick))
        ask = self._up(max(res + edge, ba - tick, bb + tick))
        step = max(tick, 0.5 * spread, 0.5 * sigma)

        for i in range(3):
            if not block_buy and buy_room > 0:
                price = self._down(bid - i * step)
                size = int(min(self.max_qty, buy_room))
                if price > 0 and size > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": price, "qty": size})
                    buy_room -= size
            if not block_sell and sell_room > 0:
                price = self._up(ask + i * step)
                size = int(min(self.max_qty, sell_room))
                if size > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": price, "qty": size})
                    sell_room -= size

        return orders[:self.max_orders]
