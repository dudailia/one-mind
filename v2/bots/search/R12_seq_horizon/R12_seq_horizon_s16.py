# Strategy: Trend-exhaustion fader that fits a rolling quadratic to ~160 steps of mid prices, takes a position in the direction of the fitted acceleration when it opposes the fitted velocity (a decelerating move about to stall), scales up when traded volume is drying up relative to its slow baseline, and rebalances toward that smoothed target every few steps so that positions last about 50-300 steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.win = 160
        self.min_win = 30
        self.mids = []
        self.last_mid = None
        self.sig2 = None
        self.acc_var = 1.0
        self.vel_var = 1.0
        self.s_ema = 0.0
        self.vf = None
        self.vs = None
        self.prev_trades = None
        self.last_pos = 0
        self.idle = 0
        self.dither_dir = 1
        self.pinv_cache = {}

    def _pinv(self, n):
        P = self.pinv_cache.get(n)
        if P is None:
            t = np.linspace(-1.0, 0.0, n)
            X = np.column_stack([np.ones(n), t, t * t])
            P = np.linalg.pinv(X)
            self.pinv_cache[n] = P
        return P

    def _new_trades(self, cur):
        prev = self.prev_trades
        if prev is None:
            return []
        lp = len(prev)
        for s in range(lp + 1):
            overlap = prev[s:]
            lo = len(overlap)
            if lo <= len(cur) and cur[:lo] == overlap:
                return cur[lo:]
        return cur

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = obs.get("mid")
        if mid is None or not (mid > 0) or math.isnan(mid):
            mid = self.last_mid
            if mid is None:
                return []
        mid = float(mid)
        pos = int(obs.get("position", 0))

        # idle tracking
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # volatility per step
        if self.last_mid is not None:
            r = mid - self.last_mid
            if self.sig2 is None:
                self.sig2 = max(r * r, (0.5 * self.tick) ** 2)
            else:
                self.sig2 += (r * r - self.sig2) / 100.0
        self.last_mid = mid
        self.mids.append(mid)
        if len(self.mids) > 400:
            del self.mids[: len(self.mids) - 400]

        # traded volume per step
        tp = obs.get("trade_prices", []) or []
        tv = obs.get("trade_volumes", []) or []
        cur = list(zip(tp, tv))
        new = self._new_trades(cur)
        self.prev_trades = cur
        v = float(sum(abs(x[1]) for x in new))
        if self.vf is None:
            self.vf = v
            self.vs = max(v, 1.0)
        else:
            self.vf += (v - self.vf) / 30.0
            self.vs += (v - self.vs) / 300.0

        # quadratic trend-shape fit
        n = len(self.mids)
        N = min(n, self.win)
        raw = 0.0
        if N >= self.min_win and self.sig2 is not None:
            y = np.asarray(self.mids[-N:], dtype=float)
            y = y - y[-1]
            a, b, c = self._pinv(N) @ y
            sigma = math.sqrt(max(self.sig2, (0.1 * self.tick) ** 2))
            scale = sigma * math.sqrt(N)
            vel_z = b / scale
            acc_z = 2.0 * c / scale
            self.acc_var += (acc_z * acc_z - self.acc_var) / 200.0
            self.vel_var += (vel_z * vel_z - self.vel_var) / 200.0
            accn = acc_z / math.sqrt(max(self.acc_var, 1e-9))
            veln = vel_z / math.sqrt(max(self.vel_var, 1e-9))
            decel = (accn * veln) < 0
            a_part = max(-1.0, min(1.0, accn / 2.0))
            if decel:
                w = min(1.0, abs(veln))
            else:
                w = 0.2
            raw = a_part * w

        self.s_ema += (raw - self.s_ema) / 25.0

        # volume dry-up amplifies exhaustion conviction
        ratio = self.vf / max(self.vs, 1e-6) if self.vs else 1.0
        mult = max(0.5, min(1.5, 1.5 - 0.5 * ratio))

        T = self.max_pos * max(-1.0, min(1.0, 1.8 * self.s_ema)) * mult
        T = max(-self.max_pos, min(self.max_pos, T))

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        orders = []
        diff = T - pos

        def mkt(side, q):
            q = int(min(self.max_qty, max(1, q)))
            if side == "buy" and asks:
                orders.append({"side": "buy", "type": "market", "qty": q})
            elif side == "sell" and bids:
                orders.append({"side": "sell", "type": "market", "qty": q})

        if abs(diff) >= 1.0:
            side = "buy" if diff > 0 else "sell"
            q = max(1, int(abs(diff) * 0.3))
            mkt(side, min(q, int(abs(diff))))
            # passive layer to work extra size cheaply
            rem = int(abs(diff)) - q
            if rem >= 2:
                if side == "buy" and bids:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(float(bids[0][0]), 2),
                                   "qty": int(min(self.max_qty, rem // 2))})
                elif side == "sell" and asks:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(float(asks[0][0]), 2),
                                   "qty": int(min(self.max_qty, rem // 2))})
        elif self.idle >= 2:
            if diff > 0.05:
                d = 1
            elif diff < -0.05:
                d = -1
            else:
                d = self.dither_dir
                self.dither_dir = -self.dither_dir
            if abs(pos + d) <= self.max_pos:
                mkt("buy" if d > 0 else "sell", 1)

        return orders[: self.max_orders]
