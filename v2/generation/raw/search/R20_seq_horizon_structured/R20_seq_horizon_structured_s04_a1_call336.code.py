# Strategy: Slow trend-follower on the mid-price path: it combines a ~800-step price-channel breakout state (turtle-style, exited on a ~300-step opposite-channel break) with a volatility-normalized 200/800-step EMA crossover, follows the trend direction, and holds each view for roughly 300-1500 steps, nudging size by a few shares as conviction changes. It ignores trade flow and book depth.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.hist = []
        self.hist_cap = 1000
        self.entry_lb = 800
        self.exit_lb = 300
        self.min_hist = 400

        self.ema_f = None
        self.ema_s = None
        self.a_f = 2.0 / (200 + 1)
        self.a_s = 2.0 / (800 + 1)

        self.var = None
        self.a_v = 0.01
        self.last_mid = None

        self.state = 0  # breakout regime: +1 long trend, -1 short trend, 0 none

    def _update(self, mid):
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        else:
            self.ema_f += self.a_f * (mid - self.ema_f)
            self.ema_s += self.a_s * (mid - self.ema_s)
        if self.last_mid is not None:
            d = mid - self.last_mid
            if self.var is None:
                self.var = max(d * d, (self.tick * 0.5) ** 2)
            else:
                self.var += self.a_v * (d * d - self.var)
        self.last_mid = mid

    def _breakout(self, mid):
        n = len(self.hist)
        if n < self.min_hist:
            return
        prior = self.hist[:-1]
        e_win = np.asarray(prior[-self.entry_lb:])
        hi = float(e_win.max())
        lo = float(e_win.min())
        x_win = np.asarray(prior[-self.exit_lb:])
        xhi = float(x_win.max())
        xlo = float(x_win.min())
        if mid > hi:
            self.state = 1
        elif mid < lo:
            self.state = -1
        elif self.state == 1 and mid < xlo:
            self.state = 0
        elif self.state == -1 and mid > xhi:
            self.state = 0

    def on_tick(self, obs: dict) -> list:
        try:
            mid = obs.get("mid")
            bb = obs.get("best_bid")
            ba = obs.get("best_ask")
            pos = int(obs.get("position", 0))
            if mid is None or not (mid > 0) or math.isnan(mid):
                return []

            self.hist.append(float(mid))
            if len(self.hist) > self.hist_cap:
                self.hist = self.hist[-self.hist_cap:]
            self._update(float(mid))
            self._breakout(float(mid))

            if len(self.hist) < 50 or self.var is None:
                return []

            sigma = math.sqrt(max(self.var, 1e-12))
            z = (self.ema_f - self.ema_s) / (sigma * math.sqrt(300.0) + 1e-9)
            trend = math.tanh(1.5 * z)

            # Before enough history for channels, use the crossover only, at reduced size.
            if len(self.hist) < self.min_hist:
                raw = 0.6 * trend
            else:
                raw = 0.5 * self.state + 0.5 * trend
                # If breakout state contradicts the crossover, damp exposure.
                if self.state != 0 and np.sign(trend) != self.state and abs(trend) > 0.3:
                    raw *= 0.5
            raw = max(-1.0, min(1.0, raw))
            target = int(round(raw * self.max_pos))

            gap = target - pos
            if abs(gap) < 1:
                return []

            # Small incremental adjustments; larger catch-up if far off target.
            step_qty = 2 if abs(gap) <= 20 else 4
            qty = min(abs(gap), step_qty, self.max_qty)
            if qty <= 0:
                return []

            orders = []
            if gap > 0:
                px = ba if (ba is not None and ba > 0) else mid + self.tick
                orders.append({"side": "buy", "type": "limit",
                               "price": round(float(px), 2), "qty": int(qty)})
            else:
                px = bb if (bb is not None and bb > 0) else mid - self.tick
                orders.append({"side": "sell", "type": "limit",
                               "price": round(float(px), 2), "qty": int(qty)})
            return orders[: self.max_orders]
        except Exception:
            return []
