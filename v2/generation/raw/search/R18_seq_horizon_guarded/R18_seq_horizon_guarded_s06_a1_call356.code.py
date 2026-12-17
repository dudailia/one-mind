# Strategy: Liquidity-resilience trader that measures how fast each side of the book refills after aggressive trades hit it (depth change plus absorbed volume), goes with the side whose hidden/replenishing liquidity is stronger, and holds 10-50 steps with hysteresis, a volatility stop and a hard time cap.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_trades = None
        self.prev_bd = None
        self.prev_ad = None
        self.prev_mid = None

        self.s = 0.0            # smoothed resilience differential
        self.s_var = 0.0        # slow variance of smoothed signal
        self.vol2 = 0.0         # EMA of squared mid changes
        self.a_fast = 2.0 / 13.0
        self.a_var = 0.02
        self.a_vol = 0.03

        self.t = 0
        self.warmup = 20
        self.dir = 0
        self.entry_t = 0
        self.entry_px = 0.0
        self.cooldown = 0

        self.min_hold = 10
        self.max_hold = 50
        self.enter_th = 0.6
        self.exit_th = -0.15

    # ---------- helpers ----------
    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        self.prev_trades = cur
        if prev is None:
            return []
        n_prev = len(prev)
        n_cur = len(cur)
        for k in range(n_prev):
            m = n_prev - k
            if m > n_cur:
                continue
            if prev[k:] == cur[:m]:
                return cur[m:]
        if n_prev == 0:
            return cur
        return cur

    def _weighted_depth(self, levels, ref, side):
        d = 0.0
        for lv in levels:
            try:
                p, q = float(lv[0]), float(lv[1])
            except Exception:
                continue
            dist = abs(ref - p) / self.tick
            d += q / (1.0 + dist / 3.0)
        return d

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        self.t += 1
        mid = float(obs.get("mid", 0.0) or 0.0)
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []
        pos = int(obs.get("position", 0))
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)
        if mid <= 0:
            return []

        new = self._new_trades(list(obs.get("trade_prices", []) or []),
                               list(obs.get("trade_volumes", []) or []))
        buy_vol = 0.0
        sell_vol = 0.0
        for _, v in new:
            if v > 0:
                buy_vol += v
            else:
                sell_vol -= v

        bd = self._weighted_depth(bids, mid, 1)
        ad = self._weighted_depth(asks, mid, -1)

        if self.prev_mid is not None:
            dm = mid - self.prev_mid
            self.vol2 += self.a_vol * (dm * dm - self.vol2)

        if self.prev_bd is not None:
            # replenishment: depth change plus volume the side absorbed
            rep_bid = (bd - self.prev_bd) + sell_vol
            rep_ask = (ad - self.prev_ad) + buy_vol
            scale = 0.5 * (bd + ad) + 1.0
            raw = (rep_bid - rep_ask) / scale
            self.s += self.a_fast * (raw - self.s)
            self.s_var += self.a_var * (self.s * self.s - self.s_var)

        self.prev_bd = bd
        self.prev_ad = ad
        self.prev_mid = mid

        if self.t <= self.warmup or self.s_var <= 1e-12:
            return []

        z = self.s / math.sqrt(self.s_var + 1e-12)
        z = max(-4.0, min(4.0, z))
        sigma = math.sqrt(max(self.vol2, 0.0))
        stop = max(8 * self.tick, 3.0 * sigma * math.sqrt(25.0))

        # ---- state machine ----
        if self.dir != 0:
            hold = self.t - self.entry_t
            adverse = self.dir * (self.entry_px - mid)
            reversal = hold >= self.min_hold and self.dir * z < self.exit_th
            if adverse > stop or hold >= self.max_hold:
                self.dir = 0
                self.cooldown = 3
            elif reversal:
                if abs(z) > self.enter_th:
                    self.dir = 1 if z > 0 else -1
                    self.entry_t = self.t
                    self.entry_px = mid
                else:
                    self.dir = 0
                    self.cooldown = 1

        if self.dir == 0:
            if self.cooldown > 0:
                self.cooldown -= 1
            elif z > self.enter_th:
                self.dir = 1
                self.entry_t = self.t
                self.entry_px = mid
            elif z < -self.enter_th:
                self.dir = -1
                self.entry_t = self.t
                self.entry_px = mid

        if self.dir == 0:
            target = 0
        else:
            strength = max(self.dir * z, 0.0)
            size = 15.0 + 45.0 * strength
            size = int(round(size / 5.0) * 5)
            size = max(10, min(self.max_pos, size))
            target = self.dir * size

        diff = target - pos
        if diff == 0:
            return []

        qty = min(self.max_qty, abs(diff))
        orders = []
        exiting = (target == 0) or (np.sign(target) != np.sign(pos) and pos != 0)
        if diff > 0:
            if abs(diff) <= 3 and not exiting and best_bid > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(best_bid, 2), "qty": qty})
            elif best_ask > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(best_ask, 2), "qty": qty})
            else:
                orders.append({"side": "buy", "type": "market", "qty": qty})
        else:
            if abs(diff) <= 3 and not exiting and best_ask > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(best_ask, 2), "qty": qty})
            elif best_bid > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(best_bid, 2), "qty": qty})
            else:
                orders.append({"side": "sell", "type": "market", "qty": qty})
        return orders[: self.max_orders]
