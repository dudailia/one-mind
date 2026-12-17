# Strategy: Impact-asymmetry trader that estimates separate Kyle-lambda price-impact coefficients for buyer- and seller-initiated volume via a decaying two-factor regression of mid returns on newly printed signed flow, and leans toward the side where trades move the price more (fragile side), stepping inventory toward a t-statistic-scaled target with small market orders plus touch-joining passive orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.decay = 0.985
        self.Sbb = 0.0
        self.Sss = 0.0
        self.Sbs = 0.0
        self.Sbm = 0.0
        self.Ssm = 0.0
        self.Smm = 0.0
        self.n = 0.0
        self.prev_trades = None
        self.prev_mid = None
        self.smooth_target = 0.0
        self.t_ema = 0.0

    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        self.prev_trades = cur
        if prev is None:
            return []
        L = len(cur)
        if L == 0:
            return []
        for s in range(0, L + 1):
            k = L - s
            if k == 0:
                return cur
            if k <= len(prev) and cur[:k] == prev[-k:]:
                return cur[k:]
        return cur

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0) or 0.0)
        position = int(obs.get("position", 0))
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []
        new = self._new_trades(list(obs.get("trade_prices", []) or []),
                               list(obs.get("trade_volumes", []) or []))

        B = 0.0
        S = 0.0
        for _, v in new:
            v = float(v)
            if v > 0:
                B += v
            elif v < 0:
                S += v

        if self.prev_mid is not None and self.prev_mid > 0 and mid > 0:
            dm = math.log(mid / self.prev_mid) * 1e4
            d = self.decay
            self.Sbb = d * self.Sbb + B * B
            self.Sss = d * self.Sss + S * S
            self.Sbs = d * self.Sbs + B * S
            self.Sbm = d * self.Sbm + B * dm
            self.Ssm = d * self.Ssm + S * dm
            self.Smm = d * self.Smm + dm * dm
            self.n = d * self.n + 1.0
        if mid > 0:
            self.prev_mid = mid

        t_stat = 0.0
        if self.n > 15 and self.Sbb > 0 and self.Sss > 0:
            r = 1e-4 * (self.Sbb + self.Sss) + 1e-9
            a = self.Sbb + r
            c = self.Sss + r
            b = self.Sbs
            det = a * c - b * b
            if det > 1e-12:
                i00 = c / det
                i11 = a / det
                i01 = -b / det
                lb = i00 * self.Sbm + i01 * self.Ssm
                ls = i01 * self.Sbm + i11 * self.Ssm
                rss = self.Smm - (lb * self.Sbm + ls * self.Ssm)
                s2 = max(rss, 1e-9) / max(self.n - 2.0, 1.0)
                var_diff = s2 * (i00 + i11 - 2.0 * i01)
                if var_diff > 1e-15:
                    t_stat = (lb - ls) / math.sqrt(var_diff)
                    if not math.isfinite(t_stat):
                        t_stat = 0.0
                    t_stat = max(-8.0, min(8.0, t_stat))

        self.t_ema = 0.8 * self.t_ema + 0.2 * t_stat
        raw_target = self.max_pos * math.tanh(self.t_ema / 2.0)
        self.smooth_target = 0.85 * self.smooth_target + 0.15 * raw_target
        target = int(round(max(-self.max_pos, min(self.max_pos, self.smooth_target))))

        orders = []
        gap = target - position
        if abs(gap) >= 1:
            side = "buy" if gap > 0 else "sell"
            mq = min(self.max_qty, max(1, int(round(abs(gap) * 0.35))))
            orders.append({"side": side, "type": "market", "qty": mq})
            rem = abs(gap) - mq
            if rem >= 1:
                lq = min(self.max_qty, int(rem))
                if side == "buy" and bids:
                    px = round(float(bids[0][0]), 2)
                    orders.append({"side": "buy", "type": "limit", "price": px, "qty": lq})
                elif side == "sell" and asks:
                    px = round(float(asks[0][0]), 2)
                    orders.append({"side": "sell", "type": "limit", "price": px, "qty": lq})
        else:
            # keep active near target: small passive probe on the side of the signal
            if bids and asks:
                if self.t_ema >= 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(float(bids[0][0]), 2), "qty": 1})
                else:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(float(asks[0][0]), 2), "qty": 1})

        return orders[: self.max_orders]
