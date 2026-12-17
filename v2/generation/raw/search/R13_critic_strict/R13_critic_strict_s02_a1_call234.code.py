# Strategy: Slow-horizon contrarian that fades the z-score of the mid price against its ~240-step rolling mean, sizing a volatility-normalized target position against the deviation and steering toward it with passive limit orders, market orders on large gaps, and small forced steps so the position keeps changing.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.window = 240
        self.min_hist = 30
        self.hist = np.zeros(self.window, dtype=float)
        self.n = 0
        self.idx = 0
        self.last_pos = None
        self.idle = 0
        self.dither_sign = 1
        self.last_mid = None

    def _valid(self, x):
        try:
            return x is not None and math.isfinite(float(x)) and float(x) > 0
        except Exception:
            return False

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        pos = int(obs.get("position", 0))
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._valid(mid):
            tp = obs.get("trade_prices") or []
            if tp and self._valid(tp[-1]):
                mid = float(tp[-1])
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        mid = float(mid)
        self.last_mid = mid
        have_bb = self._valid(bb)
        have_ba = self._valid(ba)

        # update idle counter
        if self.last_pos is None or pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # record mid
        self.hist[self.idx] = mid
        self.idx = (self.idx + 1) % self.window
        self.n = min(self.n + 1, self.window)

        orders = []

        # target position from slow z-score (contrarian)
        if self.n >= self.min_hist:
            h = self.hist if self.n == self.window else self.hist[: self.n]
            mean = float(np.mean(h))
            std = float(np.std(h))
            floor = max(2.0 * self.tick, 0.0005 * mid)
            std = max(std, floor)
            z = (mid - mean) / std
            z = max(-4.0, min(4.0, z))
            # fade deviations; ease off at extremes (possible regime shift)
            strength = math.tanh(z / 1.5)
            if abs(z) > 3.2:
                strength *= max(0.4, 1.0 - (abs(z) - 3.2))
            target = int(round(-0.85 * self.max_pos * strength))
        else:
            target = 0

        target = max(-self.max_pos, min(self.max_pos, target))
        delta = target - pos

        def mkt(side, q):
            q = int(min(max(q, 0), self.max_qty))
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": q})

        def lim(side, price, q):
            q = int(min(max(q, 0), self.max_qty))
            if q > 0 and self._valid(price):
                orders.append({"side": side, "type": "limit",
                               "price": self._round(price), "qty": q})

        forced = self.idle >= 2

        if abs(delta) >= 4 or (forced and delta != 0):
            # aggressive catch-up toward target
            q = min(abs(delta), self.max_qty) if abs(delta) >= 4 else min(abs(delta), 2)
            mkt("buy" if delta > 0 else "sell", q)
        elif delta != 0:
            # passive improvement inside spread when possible
            q = abs(delta)
            if delta > 0:
                px = bb + self.tick if have_bb else mid - self.tick
                if have_ba and px >= ba:
                    px = bb if have_bb else ba - self.tick
                lim("buy", px, q)
            else:
                px = ba - self.tick if have_ba else mid + self.tick
                if have_bb and px <= bb:
                    px = ba if have_ba else bb + self.tick
                lim("sell", px, q)
        elif forced:
            # at target but idle: small dither step, preferring to reduce inventory
            if pos > 0:
                side = "sell"
            elif pos < 0:
                side = "buy"
            else:
                side = "buy" if self.dither_sign > 0 else "sell"
                self.dither_sign = -self.dither_sign
            mkt(side, 1)

        # light passive two-sided quotes around target to harvest reversion,
        # placed one tick behind the touch (contrarian liquidity provision)
        if len(orders) < self.max_orders and have_bb and have_ba:
            room_buy = self.max_pos - pos
            room_sell = self.max_pos + pos
            if delta >= 0 and room_buy > 0 and not any(o["side"] == "buy" for o in orders):
                lim("buy", bb - self.tick, min(2, room_buy))
            if delta <= 0 and room_sell > 0 and not any(o["side"] == "sell" for o in orders):
                lim("sell", ba + self.tick, min(2, room_sell))

        return orders[: self.max_orders]
