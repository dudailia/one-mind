# Strategy: Medium-horizon trend follower that sizes a volatility-normalized position from a fast/slow EMA crossover of mid price combined with the t-statistic of a rolling regression slope, rebalancing with passive touch orders and small market orders, and dithering small amounts around its target so it never sits idle.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.ref_hist = []
        self.ema_fast = None
        self.ema_slow = None
        self.var = None
        self.last_mid = None
        self.a_fast = 2.0 / (20 + 1)
        self.a_slow = 2.0 / (80 + 1)
        self.a_var = 2.0 / (100 + 1)
        self.reg_n = 40
        self.target = 0
        self.last_pos = 0
        self.idle = 0
        self.dither_sign = 1

    def _round_price(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _signal(self):
        n = len(self.mids)
        if n < 30 or self.var is None or self.var <= 0:
            return 0.0
        sd = math.sqrt(self.var)
        macd = self.ema_fast - self.ema_slow
        # normalize crossover by step volatility scaled to the horizon gap
        macd_z = macd / (sd * math.sqrt(30.0) + 1e-12)
        m = min(self.reg_n, n)
        y = np.asarray(self.mids[-m:], dtype=float)
        x = np.arange(m, dtype=float)
        x = x - x.mean()
        sxx = float(np.dot(x, x))
        if sxx <= 0:
            return 0.0
        yc = y - y.mean()
        slope = float(np.dot(x, yc)) / sxx
        resid = yc - slope * x
        dof = max(m - 2, 1)
        s2 = float(np.dot(resid, resid)) / dof
        se = math.sqrt(s2 / sxx) if s2 > 0 else 0.0
        tstat = slope / se if se > 0 else 0.0
        s = 0.5 * math.tanh(macd_z / 1.5) + 0.5 * math.tanh(tstat / 4.0)
        return max(-1.0, min(1.0, s))

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)
        if best_bid <= 0 and bids:
            best_bid = float(bids[0][0])
        if best_ask <= 0 and asks:
            best_ask = float(asks[0][0])
        if mid <= 0:
            if best_bid > 0 and best_ask > 0:
                mid = 0.5 * (best_bid + best_ask)
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []

        # reference price estimate for the price band
        tp = obs.get("trade_prices") or []
        if tp:
            self.ref_hist.append(float(np.mean(tp[-10:])))
        else:
            self.ref_hist.append(mid)
        if len(self.ref_hist) > 300:
            self.ref_hist = self.ref_hist[-300:]
        ref = float(np.mean(self.ref_hist))
        lo_band = ref * 0.95 + self.tick
        hi_band = ref * 1.05 - self.tick

        # update state
        if self.last_mid is not None:
            d = mid - self.last_mid
            if self.var is None:
                self.var = max(d * d, (self.tick * 0.5) ** 2)
            else:
                self.var = (1 - self.a_var) * self.var + self.a_var * d * d
                self.var = max(self.var, (self.tick * 0.25) ** 2)
        self.last_mid = mid
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
        else:
            self.ema_fast += self.a_fast * (mid - self.ema_fast)
            self.ema_slow += self.a_slow * (mid - self.ema_slow)
        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-200:]

        # idle tracking
        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        # target with hysteresis
        s = self._signal()
        raw_target = int(round(self.max_pos * 0.9 * s))
        if abs(raw_target - self.target) >= 6 or (raw_target == 0 and abs(self.target) <= 6):
            self.target = raw_target
        self.target = max(-self.max_pos, min(self.max_pos, self.target))

        orders = []
        diff = self.target - pos

        if best_bid <= 0 or best_ask <= 0:
            # thin book: only market orders possible
            if diff != 0:
                q = min(abs(diff), self.max_qty)
                orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)})
            return orders

        spread = best_ask - best_bid

        if diff == 0:
            if self.idle >= 2:
                # dither around target to stay active; prefer direction of signal
                sgn = 1 if s > 0 else (-1 if s < 0 else self.dither_sign)
                self.dither_sign = -self.dither_sign
                if abs(pos + 2 * sgn) > self.max_pos:
                    sgn = -sgn
                orders.append({"side": "buy" if sgn > 0 else "sell", "type": "market", "qty": 2})
            else:
                # passive two-sided small quotes around target
                bp = self._round_price(min(max(best_bid, lo_band), hi_band))
                ap = self._round_price(max(min(best_ask, hi_band), lo_band))
                if pos + 2 <= self.max_pos:
                    orders.append({"side": "buy", "type": "limit", "price": bp, "qty": 2})
                if pos - 2 >= -self.max_pos:
                    orders.append({"side": "sell", "type": "limit", "price": ap, "qty": 2})
            return orders

        side = "buy" if diff > 0 else "sell"
        need = abs(diff)

        urgent = need >= 20 or self.idle >= 2
        if urgent:
            q = min(need, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            need -= q

        # passive remainder: improve by a tick if spread allows, else join touch
        remaining_slots = self.max_orders - len(orders)
        while need > 0 and remaining_slots > 0 and len(orders) < 3:
            q = min(need, self.max_qty)
            if side == "buy":
                px = best_bid + self.tick if spread > 2 * self.tick + 1e-9 else best_bid
                if len(orders) >= 1 and not urgent:
                    px = best_bid - self.tick * len(orders)
                px = min(max(px, lo_band), hi_band)
                px = min(px, best_ask - self.tick) if best_ask - self.tick >= lo_band else px
            else:
                px = best_ask - self.tick if spread > 2 * self.tick + 1e-9 else best_ask
                if len(orders) >= 1 and not urgent:
                    px = best_ask + self.tick * len(orders)
                px = max(min(px, hi_band), lo_band)
                px = max(px, best_bid + self.tick) if best_bid + self.tick <= hi_band else px
            orders.append({"side": side, "type": "limit", "price": self._round_price(px), "qty": int(q)})
            need -= q
            remaining_slots -= 1

        return orders
