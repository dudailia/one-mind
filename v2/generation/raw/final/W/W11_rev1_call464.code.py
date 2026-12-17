# Strategy: Asymmetric-impact liquidity trader that fits separate exponentially weighted Kyle-lambda price-impact coefficients for buyer-initiated and seller-initiated volume, reads a lopsided impact (one side of the book giving way more easily) as latent directional pressure, orthogonalizes that asymmetry against the mid's recent 10-step and 40-step returns over a rolling window, and holds a smoothed position along the residual signal.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_trades = None
        self.prev_mid = None
        self.prev_pos = 0
        self.decay = 0.985
        self.Sbb = 0.0
        self.Sss = 0.0
        self.Sbs = 0.0
        self.Sbd = 0.0
        self.Ssd = 0.0
        self.Sn = 0.0
        self.mids = []
        self.A_hist = []
        self.r10_hist = []
        self.r40_hist = []
        self.win = 200
        self.tgt_s = 0.0
        self.last_trade_step = 0
        self.dither = 1

    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        self.prev_trades = cur
        if prev is None:
            return []
        lp, lc = len(prev), len(cur)
        if lp == 0:
            return cur
        for k in range(lp + 1):
            m = lp - k
            if m > lc:
                continue
            if prev[k:] == cur[:m]:
                return cur[m:]
        return cur

    def _round_px(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        step = int(obs.get("step", 0))
        mid = float(obs["mid"])
        bb = float(obs["best_bid"])
        ba = float(obs["best_ask"])
        pos = int(obs.get("position", 0))
        prices = obs.get("trade_prices", []) or []
        vols = obs.get("trade_volumes", []) or []

        if pos != self.prev_pos:
            self.last_trade_step = step
        self.prev_pos = pos

        new = self._new_trades(prices, vols)
        B = float(sum(v for _, v in new if v > 0))
        S = float(sum(v for _, v in new if v < 0))

        if not np.isfinite(mid) or mid <= 0:
            return []
        if self.prev_mid is None:
            self.prev_mid = mid
            self.mids.append(mid)
            return []
        dm = mid - self.prev_mid
        self.prev_mid = mid
        self.mids.append(mid)
        if len(self.mids) > 41:
            self.mids.pop(0)

        # exponentially weighted two-regressor impact fit: dm = lb*B + ls*S
        g = self.decay
        self.Sbb = g * self.Sbb + B * B
        self.Sss = g * self.Sss + S * S
        self.Sbs = g * self.Sbs + B * S
        self.Sbd = g * self.Sbd + B * dm
        self.Ssd = g * self.Ssd + S * dm
        self.Sn = g * self.Sn + 1.0

        orders = []
        warmed = False
        z = 0.0
        if self.Sn > 20 and self.Sbb > 0 and self.Sss > 0:
            rb = 0.05 * self.Sbb + 1e-9
            rs = 0.05 * self.Sss + 1e-9
            a11 = self.Sbb + rb
            a22 = self.Sss + rs
            a12 = self.Sbs
            det = a11 * a22 - a12 * a12
            if det > 0:
                lb = (a22 * self.Sbd - a12 * self.Ssd) / det
                ls = (a11 * self.Ssd - a12 * self.Sbd) / det
                lb = max(lb, 0.0)
                ls = max(ls, 0.0)
                A = (lb - ls) / (lb + ls + 1e-12)
                r10 = mid - self.mids[-11] if len(self.mids) >= 11 else 0.0
                r40 = mid - self.mids[0] if len(self.mids) >= 41 else r10
                self.A_hist.append(A)
                self.r10_hist.append(r10)
                self.r40_hist.append(r40)
                if len(self.A_hist) > self.win:
                    self.A_hist.pop(0)
                    self.r10_hist.pop(0)
                    self.r40_hist.pop(0)

        n = len(self.A_hist)
        if n >= 50:
            y = np.array(self.A_hist)
            X = np.column_stack([np.ones(n), np.array(self.r10_hist), np.array(self.r40_hist)])
            XtX = X.T @ X + np.diag([1e-9, 1e-9, 1e-9]) + 1e-6 * np.eye(3) * (np.trace(X.T @ X) / 3.0)
            beta = np.linalg.solve(XtX, X.T @ y)
            res = y - X @ beta
            sd = float(np.std(res)) + 1e-9
            z = float(res[-1] / sd)
            if not np.isfinite(z):
                z = 0.0
            z = max(-4.0, min(4.0, z))
            warmed = True

        raw = self.max_pos * math.tanh(z / 1.2) if warmed else 0.0
        self.tgt_s = 0.8 * self.tgt_s + 0.2 * raw
        target = int(round(max(-self.max_pos, min(self.max_pos, self.tgt_s))))

        diff = target - pos
        spread = ba - bb
        idle = step - self.last_trade_step

        if abs(diff) >= 4:
            q = min(abs(diff), self.max_q)
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)})
            self.last_trade_step = step
        elif abs(diff) >= 1:
            q = abs(diff)
            if idle >= 2:
                orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)})
                self.last_trade_step = step
            else:
                if diff > 0:
                    px = bb + self.tick if spread > 1.5 * self.tick else bb
                    orders.append({"side": "buy", "type": "limit", "price": self._round_px(px), "qty": int(q)})
                else:
                    px = ba - self.tick if spread > 1.5 * self.tick else ba
                    orders.append({"side": "sell", "type": "limit", "price": self._round_px(px), "qty": int(q)})
        else:
            if idle >= 2 and warmed:
                side = "buy" if self.dither > 0 else "sell"
                newpos = pos + (1 if side == "buy" else -1)
                if abs(newpos) > self.max_pos:
                    side = "sell" if side == "buy" else "buy"
                orders.append({"side": side, "type": "market", "qty": 1})
                self.dither = -self.dither
                self.last_trade_step = step
            else:
                if pos < self.max_pos:
                    orders.append({"side": "buy", "type": "limit", "price": self._round_px(bb), "qty": 1})
                if pos > -self.max_pos:
                    orders.append({"side": "sell", "type": "limit", "price": self._round_px(ba), "qty": 1})

        return orders[: self.max_orders]
