# Strategy: Kalman local-linear-trend turning-point trader that filters a blended mid/trade-VWAP price into level and slope, buys when the filtered trend is accelerating upward against a falling slope and sells when it is decelerating against a rising slope, then works toward that target with passive touch quotes and small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Kalman state for the local linear trend: level, slope, covariance
        self.x0 = None
        self.x1 = 0.0
        self.p00 = 1.0
        self.p01 = 0.0
        self.p11 = 1.0

        self.prev_y = None
        self.var_dy = None
        self.prev_slope = 0.0
        self.acc = 0.0
        self.var_acc = 1e-12
        self.var_slope = 1e-12

        self.last_pos = 0
        self.idle = 0
        self.n = 0
        self.target_s = 0.0

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _measure(self, obs, mid):
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        k = min(10, len(tp), len(tv))
        if k <= 0:
            return mid
        num = 0.0
        den = 0.0
        for i in range(len(tp) - k, len(tp)):
            w = abs(float(tv[i]))
            if w <= 0:
                w = 1.0
            num += w * float(tp[i])
            den += w
        if den <= 0:
            return mid
        vwap = num / den
        spread = max(float(obs.get("spread", self.tick) or self.tick), self.tick)
        dev = max(-spread, min(spread, vwap - mid))
        return mid + 0.5 * dev

    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            pos = int(obs.get("position", 0))
            best_bid = float(obs.get("best_bid", 0.0) or 0.0)
            best_ask = float(obs.get("best_ask", 0.0) or 0.0)
            mid = float(obs.get("mid", 0.0) or 0.0)
            if mid <= 0 or not math.isfinite(mid):
                if best_bid > 0 and best_ask > 0:
                    mid = 0.5 * (best_bid + best_ask)
                else:
                    return []

            if pos != self.last_pos:
                self.idle = 0
            else:
                self.idle += 1
            self.last_pos = pos
            self.n += 1

            y = self._measure(obs, mid)

            # measurement scale
            if self.prev_y is None:
                self.prev_y = y
                self.var_dy = (self.tick * 2) ** 2
                self.x0 = y
                self.p00 = self.var_dy
                self.p11 = self.var_dy * 0.01
            dy = y - self.prev_y
            self.prev_y = y
            self.var_dy = 0.97 * self.var_dy + 0.03 * max(dy * dy, (self.tick * 0.5) ** 2)
            v = self.var_dy

            q0 = 0.10 * v
            q1 = 0.003 * v
            R = 0.6 * v

            # predict
            self.x0 += self.x1
            p00 = self.p00 + 2.0 * self.p01 + self.p11 + q0
            p01 = self.p01 + self.p11
            p11 = self.p11 + q1
            # update
            S = p00 + R
            k0 = p00 / S
            k1 = p01 / S
            inn = y - self.x0
            self.x0 += k0 * inn
            self.x1 += k1 * inn
            self.p00 = (1.0 - k0) * p00
            self.p01 = (1.0 - k0) * p01
            self.p11 = p11 - k1 * p01

            slope = self.x1
            da = slope - self.prev_slope
            self.prev_slope = slope
            self.acc = 0.8 * self.acc + 0.2 * da
            self.var_acc = 0.98 * self.var_acc + 0.02 * self.acc * self.acc
            self.var_slope = 0.98 * self.var_slope + 0.02 * slope * slope

            za = self.acc / math.sqrt(self.var_acc + 1e-14)
            zs = slope / math.sqrt(self.var_slope + 1e-14)
            za = max(-4.0, min(4.0, za))
            zs = max(-4.0, min(4.0, zs))

            # turning point: acceleration opposing the current slope is emphasized
            opposing = 1.0 if za * zs < 0 else 0.0
            sig = za * (1.0 + 0.5 * opposing) - 0.4 * zs

            warm = min(1.0, self.n / 40.0)
            raw_target = 45.0 * math.tanh(sig / 1.6) * warm
            self.target_s = 0.6 * self.target_s + 0.4 * raw_target
            target = int(round(max(-self.max_pos, min(self.max_pos, self.target_s))))

            gap = target - pos
            n_orders = 0

            def add(o):
                nonlocal n_orders
                if n_orders < self.max_orders and o["qty"] > 0:
                    orders.append(o)
                    n_orders += 1

            have_book = best_bid > 0 and best_ask > 0 and best_ask > best_bid

            if abs(gap) >= 6 or (abs(gap) >= 1 and self.idle >= 2) or not have_book:
                q = min(self.max_qty, max(1, abs(gap) // 2 if abs(gap) >= 6 else abs(gap)))
                if abs(gap) >= 1:
                    add({"side": "buy" if gap > 0 else "sell", "type": "market", "qty": int(q)})
                    rem = abs(gap) - q
                    if rem > 0 and have_book:
                        px = best_bid if gap > 0 else best_ask
                        add({"side": "buy" if gap > 0 else "sell", "type": "limit",
                             "price": self._round(px), "qty": int(min(self.max_qty, rem))})
                elif self.idle >= 2:
                    # at target but idle: nudge one share toward flat
                    side = "sell" if pos > 0 else "buy"
                    add({"side": side, "type": "market", "qty": 1})
            elif abs(gap) >= 1 and have_book:
                q = min(self.max_qty, abs(gap))
                if gap > 0:
                    px = best_bid + (self.tick if best_ask - best_bid > 1.5 * self.tick else 0.0)
                    add({"side": "buy", "type": "limit", "price": self._round(px), "qty": int(q)})
                else:
                    px = best_ask - (self.tick if best_ask - best_bid > 1.5 * self.tick else 0.0)
                    add({"side": "sell", "type": "limit", "price": self._round(px), "qty": int(q)})
            elif have_book and self.idle >= 2:
                side = "sell" if pos > 0 else "buy"
                add({"side": side, "type": "market", "qty": 1})
            elif have_book:
                # at target: light two-sided passive quotes to keep turning over
                add({"side": "buy", "type": "limit", "price": self._round(best_bid), "qty": 1})
                add({"side": "sell", "type": "limit", "price": self._round(best_ask), "qty": 1})
        except Exception:
            return []
        return orders
