import math
import numpy as np


class Strategy:
    """
    EMA crossover + RSI filter, tuned in my backtest notebook.
    Fast EMA over slow EMA = uptrend, go long, unless RSI says overbought.
    Fast under slow = downtrend, go short, unless RSI says oversold.
    RSI extremes also give a fade signal. My backtest says this works, so it works.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # "Tuned" parameters (grid search, best Sharpe in sample)
        self.fast_n = 9
        self.slow_n = 26
        self.rsi_n = 14
        self.rsi_hi = 72.0
        self.rsi_lo = 28.0
        self.rsi_extreme_hi = 82.0
        self.rsi_extreme_lo = 18.0
        self.warmup = 30
        self.base_target = 60          # moderate: don't use full limit on trend signal
        self.fade_target = 30          # smaller size on RSI fades
        self.stop_mult = 3.0           # stop at 3x average abs move from entry
        self.cooldown_steps = 5        # after stop-out, sit out a few steps
        self.max_orders_use = 3        # chunks per step toward target

        self.alpha_fast = 2.0 / (self.fast_n + 1.0)
        self.alpha_slow = 2.0 / (self.slow_n + 1.0)

        self.ema_fast = None
        self.ema_slow = None
        self.avg_gain = None
        self.avg_loss = None
        self.avg_absmove = None
        self.last_mid = None
        self.n = 0

        self.entry_price = None
        self.entry_side = 0
        self.cooldown = 0
        self.prev_cross = 0

    # ---------- helpers ----------
    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _valid(self, x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    def _update_indicators(self, mid):
        self.n += 1
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
            self.last_mid = mid
            return
        self.ema_fast += self.alpha_fast * (mid - self.ema_fast)
        self.ema_slow += self.alpha_slow * (mid - self.ema_slow)

        chg = mid - self.last_mid
        self.last_mid = mid
        gain = chg if chg > 0 else 0.0
        loss = -chg if chg < 0 else 0.0
        a = 1.0 / self.rsi_n
        if self.avg_gain is None:
            self.avg_gain = gain
            self.avg_loss = loss
            self.avg_absmove = abs(chg)
        else:
            self.avg_gain += a * (gain - self.avg_gain)
            self.avg_loss += a * (loss - self.avg_loss)
            self.avg_absmove += a * (abs(chg) - self.avg_absmove)

    def _rsi(self):
        if self.avg_gain is None:
            return 50.0
        if self.avg_loss <= 1e-12:
            return 100.0 if self.avg_gain > 1e-12 else 50.0
        rs = self.avg_gain / self.avg_loss
        return 100.0 - 100.0 / (1.0 + rs)

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = obs.get("mid")
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        pos = int(obs.get("position", 0))

        if not self._valid(mid):
            if self._valid(best_bid) and self._valid(best_ask):
                mid = 0.5 * (best_bid + best_ask)
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []

        self._update_indicators(float(mid))

        if self.n < self.warmup:
            return []

        rsi = self._rsi()
        cross = 1 if self.ema_fast > self.ema_slow else -1

        # --- track entry for stop-loss ---
        if pos == 0:
            self.entry_price = None
            self.entry_side = 0
        else:
            side = 1 if pos > 0 else -1
            if side != self.entry_side or self.entry_price is None:
                self.entry_side = side
                self.entry_price = mid

        if self.cooldown > 0:
            self.cooldown -= 1

        # --- stop-loss check ---
        stop_hit = False
        if self.entry_price is not None and self.avg_absmove is not None:
            stop_dist = max(self.stop_mult * self.avg_absmove * math.sqrt(self.slow_n), 5 * self.tick)
            if self.entry_side > 0 and mid < self.entry_price - stop_dist:
                stop_hit = True
            elif self.entry_side < 0 and mid > self.entry_price + stop_dist:
                stop_hit = True

        # --- signal -> target position ---
        if stop_hit:
            target = 0
            self.cooldown = self.cooldown_steps
        elif self.cooldown > 0:
            target = 0 if pos != 0 and np.sign(pos) != cross else pos
            target = 0 if target != pos else target
        else:
            if rsi >= self.rsi_extreme_hi:
                target = -self.fade_target
            elif rsi <= self.rsi_extreme_lo:
                target = self.fade_target
            elif cross > 0 and rsi < self.rsi_hi:
                target = self.base_target
            elif cross < 0 and rsi > self.rsi_lo:
                target = -self.base_target
            else:
                # trend but stretched: hold half
                target = int(np.sign(pos)) * min(abs(pos), self.base_target // 2) if np.sign(pos) == cross else 0

            # fresh crossover: full conviction
            if cross != self.prev_cross and self.rsi_lo < rsi < self.rsi_hi:
                target = cross * self.base_target

        self.prev_cross = cross
        target = max(-self.max_pos, min(self.max_pos, int(target)))

        diff = target - pos
        if diff == 0:
            return []

        orders = []
        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)
        n_orders = min(self.max_orders_use, self.max_orders)

        # urgency: stops and fresh signals cross the spread; small adjustments too (minute horizon)
        if side == "buy":
            if self._valid(best_ask):
                px = self._round(best_ask + self.tick)
                ptype = "limit"
            else:
                px = None
                ptype = "market"
        else:
            if self._valid(best_bid):
                px = self._round(best_bid - self.tick)
                ptype = "limit"
            else:
                px = None
                ptype = "market"

        for _ in range(n_orders):
            if remaining <= 0:
                break
            q = min(self.max_qty, remaining)
            if ptype == "limit" and px is not None and px > 0:
                orders.append({"side": side, "type": "limit", "price": float(px), "qty": int(q)})
            else:
                orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q

        return orders
