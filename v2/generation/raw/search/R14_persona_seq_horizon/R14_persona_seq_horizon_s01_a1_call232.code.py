# Strategy: Merchant-desk trend rider that enters on a breakout to a new multi-hundred-step high or low, pyramids while price keeps making new extremes, trims on pullbacks, and exits when price stops printing new highs (or lows) or breaks a volatility-scaled trailing stop.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.hist = []
        self.max_hist = 2000

        # trend state: +1 long trend, -1 short trend, 0 flat / probing
        self.state = 0
        self.extreme = None          # best price reached in the trend
        self.since_extreme = 0       # observations since last new extreme
        self.stale_limit = 350       # "price stopped making new highs"
        self.breakout_lb = 400       # Donchian lookback for entries
        self.min_hist = 120

        self.ef = None
        self.es = None
        self.af = 2.0 / (60 + 1)
        self.as_ = 2.0 / (300 + 1)
        self.last_mid = None

    def _valid(self, x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        if not self._valid(mid):
            tp = obs.get("trade_prices") or []
            mid = tp[-1] if tp and self._valid(tp[-1]) else self.last_mid
        if not self._valid(mid):
            return []
        mid = float(mid)
        self.last_mid = mid

        self.hist.append(mid)
        if len(self.hist) > self.max_hist:
            self.hist = self.hist[-self.max_hist:]
        n = len(self.hist)

        if self.ef is None:
            self.ef = mid
            self.es = mid
        else:
            self.ef += self.af * (mid - self.ef)
            self.es += self.as_ * (mid - self.es)

        pos = int(obs.get("position", 0) or 0)

        # order flow imbalance from recent prints
        vols = obs.get("trade_volumes") or []
        recent = vols[-20:]
        tot = sum(abs(v) for v in recent)
        flow = (sum(recent) / tot) if tot > 0 else 0.0

        if n < 20:
            target = 0.0
        else:
            arr = np.asarray(self.hist[-(self.breakout_lb + 50):], dtype=float)
            d = np.diff(arr[-301:])
            sigma = float(np.std(d)) if d.size > 2 else 0.0
            sigma = max(sigma, self.tick * 0.5)
            stop_dist = max(3.0 * sigma * math.sqrt(150.0), 8 * self.tick)
            slope_z = (self.ef - self.es) / (sigma * math.sqrt(100.0))

            L = min(self.breakout_lb, n - 1)
            prior = arr[-L - 1:-1]
            prior_high = float(np.max(prior))
            prior_low = float(np.min(prior))

            # --- trend state machine ---
            if self.state == 1:
                if mid > self.extreme:
                    self.extreme = mid
                    self.since_extreme = 0
                else:
                    self.since_extreme += 1
                stop = self.extreme - stop_dist
                if mid < stop or self.since_extreme > self.stale_limit:
                    self.state = 0
            elif self.state == -1:
                if mid < self.extreme:
                    self.extreme = mid
                    self.since_extreme = 0
                else:
                    self.since_extreme += 1
                stop = self.extreme + stop_dist
                if mid > stop or self.since_extreme > self.stale_limit:
                    self.state = 0

            if self.state == 0 and n >= self.min_hist:
                if mid > prior_high and self.ef > self.es:
                    self.state = 1
                    self.extreme = mid
                    self.since_extreme = 0
                elif mid < prior_low and self.ef < self.es:
                    self.state = -1
                    self.extreme = mid
                    self.since_extreme = 0

            # --- target sizing: pyramid near the extreme, trim on pullbacks ---
            if self.state == 1:
                stop = self.extreme - stop_dist
                frac = (mid - stop) / max(self.extreme - stop, 1e-9)
                frac = min(max(frac, 0.0), 1.0)
                staleness = 1.0 - 0.4 * min(self.since_extreme / self.stale_limit, 1.0)
                target = (30.0 + 70.0 * frac) * staleness
            elif self.state == -1:
                stop = self.extreme + stop_dist
                frac = (stop - mid) / max(stop - self.extreme, 1e-9)
                frac = min(max(frac, 0.0), 1.0)
                staleness = 1.0 - 0.4 * min(self.since_extreme / self.stale_limit, 1.0)
                target = -(30.0 + 70.0 * frac) * staleness
            else:
                # flat: small probe leaning with the medium-term drift
                target = 25.0 * math.tanh(slope_z)

        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        side = None
        qty = 0
        if abs(diff) >= 1.0:
            qty = int(min(4, max(1, math.ceil(abs(diff) / 5.0))))
            side = "buy" if diff > 0 else "sell"
        else:
            # at target: lean one share with the tape, stays within a tight band
            if flow > 0.15:
                side, qty = "buy", 1
            elif flow < -0.15:
                side, qty = "sell", 1
            elif self.state != 0:
                side, qty = ("buy", 1) if self.state > 0 and pos < target + 2 else ("sell", 1)

        if side is None or qty <= 0:
            return []

        if side == "buy":
            qty = min(qty, self.max_pos - pos, self.max_qty)
        else:
            qty = min(qty, self.max_pos + pos, self.max_qty)
        if qty <= 0:
            return []

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        if side == "buy" and self._valid(best_ask):
            price = round(round(float(best_ask) / self.tick) * self.tick, 2)
            return [{"side": "buy", "type": "limit", "price": price, "qty": int(qty)}]
        if side == "sell" and self._valid(best_bid):
            price = round(round(float(best_bid) / self.tick) * self.tick, 2)
            return [{"side": "sell", "type": "limit", "price": price, "qty": int(qty)}]
        return [{"side": side, "type": "market", "qty": int(qty)}]
