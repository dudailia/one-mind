# Strategy: Trades FLSH on a fast/slow EMA crossover (8 vs 48 steps), sizing toward a volatility-normalised target with tanh, taking liquidity for large gaps, quoting passively for small ones, and forcing small trades so it never sits idle.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.fast_n = 8
        self.slow_n = 48
        self.a_fast = 2.0 / (self.fast_n + 1.0)
        self.a_slow = 2.0 / (self.slow_n + 1.0)

        self.ema_fast = None
        self.ema_slow = None
        self.hist = []
        self.hist_cap = 200

        self.last_pos = None
        self.idle = 0
        self.last_mid = None
        self.cap_frac = 0.9          # max fraction of position limit used
        self.aggr_threshold = 3      # shares gap that triggers aggressive trading
        self.max_aggr_orders = 3     # chunks per step when aggressive

    # ------------------------------------------------------------------ helpers
    def _finite(self, x):
        try:
            return x is not None and math.isfinite(float(x)) and float(x) > 0
        except Exception:
            return False

    def _round_px(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _update_ema(self, price):
        if self.ema_fast is None:
            self.ema_fast = price
            self.ema_slow = price
        else:
            self.ema_fast += self.a_fast * (price - self.ema_fast)
            self.ema_slow += self.a_slow * (price - self.ema_slow)

    # ------------------------------------------------------------------ main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        pos = int(obs.get("position", 0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        mid = obs.get("mid")

        if not self._finite(mid):
            if self._finite(best_bid) and self._finite(best_ask):
                mid = 0.5 * (float(best_bid) + float(best_ask))
            else:
                tp = obs.get("trade_prices") or []
                if tp and self._finite(tp[-1]):
                    mid = float(tp[-1])
                elif self.last_mid is not None:
                    mid = self.last_mid
                else:
                    return []
        mid = float(mid)

        # Seed EMAs from trade history on the very first call
        if self.ema_fast is None:
            tp = [float(p) for p in (obs.get("trade_prices") or []) if self._finite(p)]
            for p in tp:
                self._update_ema(p)
                self.hist.append(p)
        self._update_ema(mid)
        self.hist.append(mid)
        if len(self.hist) > self.hist_cap:
            self.hist = self.hist[-self.hist_cap:]
        self.last_mid = mid

        # idle tracking
        if self.last_pos is None or pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # Volatility scale for the EMA gap
        h = np.asarray(self.hist[-100:], dtype=float)
        if len(h) >= 5:
            d = np.diff(h)
            sigma = float(np.std(d))
        else:
            sigma = 0.0
        sigma = max(sigma, self.tick * 0.5, mid * 1e-5)
        scale = sigma * math.sqrt(self.fast_n)

        gap = self.ema_fast - self.ema_slow
        z = gap / scale
        cap = int(self.max_pos * self.cap_frac)
        target = int(round(cap * math.tanh(0.8 * z)))
        target = max(-self.max_pos, min(self.max_pos, target))

        delta = target - pos

        # Activity guarantee: never stay flat-footed for more than 2 steps
        forced = False
        if self.idle >= 2 and abs(delta) < self.aggr_threshold:
            forced = True
            if delta != 0:
                delta = int(math.copysign(max(abs(delta), 2), delta))
            else:
                if pos > 0:
                    delta = -2
                elif pos < 0:
                    delta = 2
                else:
                    delta = 2 if gap >= 0 else -2

        if delta == 0:
            return []

        # Clamp to position limits
        if pos + delta > self.max_pos:
            delta = self.max_pos - pos
        if pos + delta < -self.max_pos:
            delta = -self.max_pos - pos
        if delta == 0:
            return []

        side = "buy" if delta > 0 else "sell"
        remaining = abs(delta)
        orders = []
        have_book = self._finite(best_bid) and self._finite(best_ask)

        aggressive = forced or remaining >= self.aggr_threshold
        if aggressive:
            n_orders = min(self.max_aggr_orders, self.max_orders)
            while remaining > 0 and len(orders) < n_orders:
                q = min(self.max_qty, remaining)
                if have_book:
                    if side == "buy":
                        px = self._round_px(float(best_ask) + 2 * self.tick)
                    else:
                        px = self._round_px(float(best_bid) - 2 * self.tick)
                    orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
                else:
                    orders.append({"side": side, "type": "market", "qty": int(q)})
                remaining -= q
        else:
            q = min(self.max_qty, remaining)
            if have_book:
                spread = float(best_ask) - float(best_bid)
                if side == "buy":
                    px = float(best_bid) + (self.tick if spread > 2 * self.tick else 0.0)
                else:
                    px = float(best_ask) - (self.tick if spread > 2 * self.tick else 0.0)
                orders.append({"side": side, "type": "limit", "price": self._round_px(px), "qty": int(q)})
            else:
                orders.append({"side": side, "type": "market", "qty": int(q)})

        return orders
