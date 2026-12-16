import math
import numpy as np


class Strategy:
    """
    FLSH scalper v3.2 -- "tuned" EMA crossover + RSI + Bollinger combo.
    My backtest says this works, so it works.

    Logic:
      - Build a mid-price series every tick.
      - Fast/slow EMA crossover gives trend direction.
      - RSI filters out entries that are already overbought/oversold.
      - Bollinger band touches give mean-reversion scalps when trend is flat.
      - Fixed stop-loss / take-profit in ticks, plus a max hold time.
      - Enter with marketable limits (cross the spread by a tick) -- small size, many trades.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # "optimized" parameters (grid-searched, obviously)
        self.fast_n = 8
        self.slow_n = 21
        self.rsi_n = 14
        self.bb_n = 20
        self.bb_k = 2.0
        self.rsi_ob = 70.0
        self.rsi_os = 30.0
        self.warmup = 25

        self.unit = 10          # shares per entry
        self.max_units = 3      # pyramiding up to 30 shares
        self.tp_ticks = 12
        self.sl_ticks = 8
        self.max_hold = 60
        self.cooldown_steps = 3

        self.a_fast = 2.0 / (self.fast_n + 1)
        self.a_slow = 2.0 / (self.slow_n + 1)
        self.ema_fast = None
        self.ema_slow = None
        self.prev_diff = None

        self.avg_gain = None
        self.avg_loss = None
        self.last_mid = None

        self.mids = []
        self.n = 0

        self.entry_price = None
        self.entry_step = None
        self.last_trade_step = -999
        self.last_pos = 0

    # ---------- helpers ----------
    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _update_indicators(self, mid):
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
        else:
            self.ema_fast += self.a_fast * (mid - self.ema_fast)
            self.ema_slow += self.a_slow * (mid - self.ema_slow)

        if self.last_mid is not None:
            ch = mid - self.last_mid
            g = ch if ch > 0 else 0.0
            l = -ch if ch < 0 else 0.0
            if self.avg_gain is None:
                self.avg_gain, self.avg_loss = g, l
            else:
                a = 1.0 / self.rsi_n
                self.avg_gain += a * (g - self.avg_gain)
                self.avg_loss += a * (l - self.avg_loss)
        self.last_mid = mid

        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-200:]

    def _rsi(self):
        if self.avg_gain is None:
            return 50.0
        if self.avg_loss < 1e-12:
            return 100.0 if self.avg_gain > 1e-12 else 50.0
        rs = self.avg_gain / self.avg_loss
        return 100.0 - 100.0 / (1.0 + rs)

    def _bands(self):
        w = self.mids[-self.bb_n:]
        m = sum(w) / len(w)
        var = sum((x - m) ** 2 for x in w) / len(w)
        sd = math.sqrt(var)
        return m - self.bb_k * sd, m, m + self.bb_k * sd, sd

    def _buy(self, qty, best_ask):
        qty = int(min(qty, self.max_qty))
        if qty <= 0:
            return []
        return [{"side": "buy", "type": "limit",
                 "price": self._round(best_ask + self.tick), "qty": qty}]

    def _sell(self, qty, best_bid):
        qty = int(min(qty, self.max_qty))
        if qty <= 0:
            return []
        return [{"side": "sell", "type": "limit",
                 "price": self._round(best_bid - self.tick), "qty": qty}]

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        mid = obs.get("mid")

        if mid is None or best_bid is None or best_ask is None:
            return []
        if not (math.isfinite(mid) and math.isfinite(best_bid) and math.isfinite(best_ask)):
            return []
        if best_bid <= 0 or best_ask <= 0 or best_ask < best_bid:
            return []

        self.n += 1
        self._update_indicators(mid)

        # track entry price on position changes (rough VWAP of the position)
        if pos != self.last_pos:
            if pos == 0:
                self.entry_price = None
                self.entry_step = None
            elif self.last_pos == 0 or (pos > 0) != (self.last_pos > 0):
                self.entry_price = mid
                self.entry_step = step
            elif abs(pos) > abs(self.last_pos):
                added = abs(pos) - abs(self.last_pos)
                ep = self.entry_price if self.entry_price is not None else mid
                self.entry_price = (ep * abs(self.last_pos) + mid * added) / abs(pos)
            self.last_trade_step = step
            self.last_pos = pos

        if self.n < self.warmup:
            return []

        orders = []
        diff = self.ema_fast - self.ema_slow
        rsi = self._rsi()
        lower, basis, upper, sd = self._bands()
        spread = best_ask - best_bid

        # ----- exits first: stop / target / time -----
        if pos != 0 and self.entry_price is not None:
            move_ticks = (mid - self.entry_price) / self.tick * (1 if pos > 0 else -1)
            held = step - (self.entry_step if self.entry_step is not None else step)
            exit_now = (move_ticks >= self.tp_ticks or
                        move_ticks <= -self.sl_ticks or
                        held >= self.max_hold)
            # trend reversal exit
            if pos > 0 and diff < 0 and self.prev_diff is not None and self.prev_diff >= 0:
                exit_now = True
            if pos < 0 and diff > 0 and self.prev_diff is not None and self.prev_diff <= 0:
                exit_now = True
            # RSI extreme exit
            if pos > 0 and rsi > 80:
                exit_now = True
            if pos < 0 and rsi < 20:
                exit_now = True

            if exit_now:
                remaining = abs(pos)
                while remaining > 0 and len(orders) < self.max_orders:
                    q = min(remaining, self.max_qty)
                    if pos > 0:
                        orders += self._sell(q, best_bid)
                    else:
                        orders += self._buy(q, best_ask)
                    remaining -= q
                self.prev_diff = diff
                return orders

        # ----- entries -----
        if step - self.last_trade_step < self.cooldown_steps:
            self.prev_diff = diff
            return orders

        # don't chase if spread is silly wide vs volatility
        if sd > 0 and spread > 3 * sd + 2 * self.tick:
            self.prev_diff = diff
            return orders

        signal = 0
        crossed_up = self.prev_diff is not None and self.prev_diff <= 0 < diff
        crossed_dn = self.prev_diff is not None and self.prev_diff >= 0 > diff

        # trend signal: crossover confirmed by RSI not exhausted
        if crossed_up and rsi < self.rsi_ob:
            signal = 1
        elif crossed_dn and rsi > self.rsi_os:
            signal = -1
        else:
            # mean-reversion signal when trend is flat-ish
            flat = sd > 0 and abs(diff) < 0.5 * sd
            if flat and mid < lower and rsi < self.rsi_os:
                signal = 1
            elif flat and mid > upper and rsi > self.rsi_ob:
                signal = -1
            # pyramid in direction of established trend on pullback
            elif pos > 0 and diff > 0 and mid < self.ema_fast and rsi < 55:
                signal = 1
            elif pos < 0 and diff < 0 and mid > self.ema_fast and rsi > 45:
                signal = -1

        cap = min(self.max_pos, self.unit * self.max_units)
        if signal == 1:
            if pos < 0:
                # flip: close short then go long
                q = min(abs(pos), self.max_qty)
                orders += self._buy(q, best_ask)
            elif pos + self.unit <= cap:
                orders += self._buy(self.unit, best_ask)
        elif signal == -1:
            if pos > 0:
                q = min(pos, self.max_qty)
                orders += self._sell(q, best_bid)
            elif -pos + self.unit <= cap:
                orders += self._sell(self.unit, best_bid)

        self.prev_diff = diff
        return orders[: self.max_orders]
