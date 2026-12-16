# Strategy: Slow trend follower that sizes a position from the volatility-normalized gap between 150- and 600-step EMAs of the mid price, holds that direction while ignoring short noise, and keeps trading by working a small alternating inventory wiggle around the target with passive quotes and a market-order fallback.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.fast_span = 150.0
        self.slow_span = 600.0
        self.a_fast = 2.0 / (self.fast_span + 1.0)
        self.a_slow = 2.0 / (self.slow_span + 1.0)
        self.a_vol = 2.0 / (300.0 + 1.0)

        self.ema_fast = None
        self.ema_slow = None
        self.var = None
        self.last_mid = None

        self.wiggle = 3
        self.cap = self.max_pos - self.wiggle - 2
        self.trend_target = 0
        self.quant = 10

        self.prev_pos = None
        self.since_change = 0
        self.n = 0

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _update(self, mid):
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
            self.var = (mid * 0.0005) ** 2
            self.last_mid = mid
            return
        r = mid - self.last_mid
        self.last_mid = mid
        self.var = (1 - self.a_vol) * self.var + self.a_vol * r * r
        self.ema_fast += self.a_fast * (mid - self.ema_fast)
        self.ema_slow += self.a_slow * (mid - self.ema_slow)

    def _compute_target(self):
        if self.n < 60:
            return 0
        sigma = math.sqrt(max(self.var, 1e-12))
        gap = self.ema_fast - self.ema_slow
        # normalize by noise expected over the slow horizon
        s = gap / (sigma * math.sqrt(self.slow_span) * 0.35 + 1e-12)
        warm = min(1.0, self.n / self.slow_span)
        raw = self.cap * math.tanh(1.2 * s) * (0.4 + 0.6 * warm)
        q = int(round(raw / self.quant)) * self.quant
        q = max(-self.cap, min(self.cap, q))
        # hysteresis: only move the core target on a meaningful change
        if abs(q - self.trend_target) >= self.quant:
            if abs(raw - self.trend_target) > 0.75 * self.quant:
                self.trend_target = q
        return self.trend_target

    def on_tick(self, obs: dict) -> list:
        try:
            mid = float(obs.get("mid", 0.0) or 0.0)
            bid = float(obs.get("best_bid", 0.0) or 0.0)
            ask = float(obs.get("best_ask", 0.0) or 0.0)
            pos = int(obs.get("position", 0))
            step = int(obs.get("step", self.n))

            if mid <= 0 or not math.isfinite(mid):
                if bid > 0 and ask > 0:
                    mid = 0.5 * (bid + ask)
                else:
                    tp = obs.get("trade_prices") or []
                    if not tp:
                        return []
                    mid = float(tp[-1])

            if self.prev_pos is None or pos != self.prev_pos:
                self.since_change = 0
            else:
                self.since_change += 1
            self.prev_pos = pos

            self._update(mid)
            self.n += 1
            core = self._compute_target()

            # alternating inventory wiggle (period 4) keeps the book active
            w = self.wiggle if (step // 2) % 2 == 0 else -self.wiggle
            target = max(-self.max_pos, min(self.max_pos, core + w))
            diff = target - pos

            orders = []
            if bid <= 0 or ask <= 0 or ask <= bid:
                bid = mid - self.tick
                ask = mid + self.tick
            spread = ask - bid

            if diff == 0:
                if self.since_change >= 2:
                    # nudge toward the opposite wiggle side to stay active
                    nudge = -1 if w > 0 else 1
                    if abs(pos + nudge) <= self.max_pos:
                        orders.append({"side": "buy" if nudge > 0 else "sell",
                                       "type": "market", "qty": 1})
                return orders

            side = "buy" if diff > 0 else "sell"
            ad = abs(diff)

            if ad > 15:
                # large gap = genuine trend change: move aggressively
                q = min(self.max_qty, ad)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                rem = ad - q
                if rem > 0:
                    px = bid if side == "buy" else ask
                    orders.append({"side": side, "type": "limit",
                                   "price": self._round(px), "qty": int(min(self.max_qty, rem))})
                return orders

            if self.since_change >= 2:
                q = min(ad, 3, self.max_qty)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                rem = ad - q
                if rem > 0:
                    px = bid if side == "buy" else ask
                    orders.append({"side": side, "type": "limit",
                                   "price": self._round(px), "qty": int(min(self.max_qty, rem))})
                return orders

            # passive working order, improving inside the spread when room exists
            if side == "buy":
                px = bid + self.tick if spread > 2.5 * self.tick else bid
            else:
                px = ask - self.tick if spread > 2.5 * self.tick else ask
            orders.append({"side": side, "type": "limit",
                           "price": self._round(px), "qty": int(min(self.max_qty, ad))})
            return orders[: self.max_orders]
        except Exception:
            return []
