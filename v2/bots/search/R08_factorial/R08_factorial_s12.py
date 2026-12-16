# Strategy: Short-horizon mid-price momentum that enters in the direction of the normalized 4-step mid change, scales into and out of the position in 10-share increments, holds each trade for roughly 15-45 steps, and flips or exits when the hold expires or the signal reverses strongly.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.vol = None
        self.k = 4
        self.dir = 0
        self.target = 0
        self.entry_step = 0
        self.hold_len = 30
        self.no_trade_streak = 0
        self.last_sign = 1
        self.last_mid = None

    def _signal(self):
        n = len(self.mids)
        if n <= self.k:
            return 0.0
        r = self.mids[-1] - self.mids[-1 - self.k]
        v = self.vol if self.vol is not None else self.tick
        v = max(v, 0.5 * self.tick)
        return r / (v * math.sqrt(self.k) + 1e-12)

    def _start(self, d, step):
        self.dir = d
        self.entry_step = step
        self.hold_len = int(np.random.randint(15, 46))
        self.target = d * self.max_pos

    def _book_price(self, levels, qty, fallback):
        try:
            cum = 0
            price = None
            for lv in levels:
                p, q = float(lv[0]), float(lv[1])
                price = p
                cum += q
                if cum >= qty:
                    break
            if price is None or not math.isfinite(price):
                return fallback
            return price
        except Exception:
            return fallback

    def on_tick(self, obs: dict) -> list:
        try:
            step = int(obs.get("step", 0))
            mid = obs.get("mid", None)
            if mid is None or not isinstance(mid, (int, float)) or not math.isfinite(mid) or mid <= 0:
                mid = self.last_mid
            if mid is None:
                return []
            mid = float(mid)
            self.last_mid = mid

            if self.mids:
                d = mid - self.mids[-1]
                if d > 0:
                    self.last_sign = 1
                elif d < 0:
                    self.last_sign = -1
                ad = abs(d)
                if self.vol is None:
                    self.vol = max(ad, self.tick)
                else:
                    self.vol = 0.95 * self.vol + 0.05 * ad
            self.mids.append(mid)
            if len(self.mids) > 400:
                self.mids = self.mids[-400:]

            z = self._signal()
            pos = int(obs.get("position", 0))

            # --- decision logic ---
            if self.dir == 0:
                if self.no_trade_streak < 2:
                    thr = 1.0
                elif self.no_trade_streak < 5:
                    thr = 0.5
                else:
                    thr = 0.0
                if z != 0.0 and abs(z) > thr:
                    self._start(1 if z > 0 else -1, step)
                elif self.no_trade_streak >= 6:
                    s = (1 if z > 0 else -1) if z != 0.0 else self.last_sign
                    self._start(s, step)
                else:
                    self.target = 0
            else:
                age = step - self.entry_step
                aligned = z * self.dir
                if age >= self.hold_len or (age >= 10 and aligned < -2.0):
                    if aligned < -0.8:
                        self._start(-self.dir, step)
                    elif aligned > 1.5 and age < 50:
                        # signal still strongly confirms: extend modestly, capped at 50 steps
                        self.hold_len = min(50, self.hold_len + 5)
                        self.target = self.dir * self.max_pos
                    else:
                        self.dir = 0
                        self.target = 0
                else:
                    strength = min(1.0, max(0.5, 0.75 + 0.15 * aligned))
                    size = int(round(self.max_pos * strength / 10.0)) * 10
                    size = max(10, min(self.max_pos, size))
                    self.target = self.dir * size

            # --- execution ---
            diff = self.target - pos
            orders = []
            if diff != 0:
                qty = min(abs(diff), self.max_qty)
                best_bid = obs.get("best_bid", None)
                best_ask = obs.get("best_ask", None)
                if diff > 0:
                    asks = obs.get("asks", []) or []
                    fb = best_ask if (isinstance(best_ask, (int, float)) and math.isfinite(best_ask) and best_ask > 0) else None
                    price = self._book_price(asks, qty, fb)
                    if price is None:
                        orders.append({"side": "buy", "type": "market", "qty": int(qty)})
                    else:
                        price = round(round(price / self.tick) * self.tick, 2)
                        orders.append({"side": "buy", "type": "limit", "price": float(price), "qty": int(qty)})
                else:
                    bids = obs.get("bids", []) or []
                    fb = best_bid if (isinstance(best_bid, (int, float)) and math.isfinite(best_bid) and best_bid > 0) else None
                    price = self._book_price(bids, qty, fb)
                    if price is None:
                        orders.append({"side": "sell", "type": "market", "qty": int(qty)})
                    else:
                        price = round(round(price / self.tick) * self.tick, 2)
                        orders.append({"side": "sell", "type": "limit", "price": float(price), "qty": int(qty)})

            if orders:
                self.no_trade_streak = 0
            else:
                self.no_trade_streak += 1
            return orders[: self.max_orders]
        except Exception:
            return []
