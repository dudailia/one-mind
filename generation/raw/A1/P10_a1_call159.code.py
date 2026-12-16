import math
import numpy as np


class Strategy:
    """
    Conservative multigenerational family-office mandate, translated to one stock.

    Principles:
      - Capital preservation first; returns second.
      - Long-only. No shorting, no leverage. Hold a modest strategic allocation.
      - Patient accumulation: buy only at a discount to a slow-moving fair value,
        using passive limit orders through the "private bank" (never chase).
      - Trim when the stock is rich relative to fair value.
      - Respect turbulence: when volatility spikes against its norm, halve exposure.
      - Hard drawdown discipline: if the account loses too much from its peak,
        go to cash and wait out a cooling-off period before re-entering.
      - Small clips, low turnover.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Strategic allocation: modest long core, capped well below the limit
        self.core_frac = 0.30
        self.max_frac = 0.60

        self.warmup = 40
        self.slow_alpha = 2.0 / (200 + 1)   # fair value anchor
        self.fast_alpha = 2.0 / (20 + 1)
        self.var_fast_alpha = 2.0 / (20 + 1)
        self.var_slow_alpha = 2.0 / (300 + 1)

        self.slow_ema = None
        self.fast_ema = None
        self.var_fast = None
        self.var_slow = None
        self.last_mid = None

        self.peak_equity = None
        self.start_equity = None
        self.dd_limit = 0.04          # relative to deployed capital scale
        self.cooldown_steps = 150
        self.cooldown_until = -1

        self.clip = max(1, min(5, self.max_qty))
        self.rebalance_band = 5       # don't trade for small deviations
        self.last_trade_step = -1000
        self.min_gap_steps = 3        # low turnover

    # ---------- helpers ----------
    def _round_down(self, p):
        return math.floor(p / self.tick + 1e-9) * self.tick

    def _round_up(self, p):
        return math.ceil(p / self.tick - 1e-9) * self.tick

    def _update_stats(self, mid):
        if self.slow_ema is None:
            self.slow_ema = mid
            self.fast_ema = mid
            self.last_mid = mid
            self.var_fast = 0.0
            self.var_slow = 0.0
            return
        self.slow_ema += self.slow_alpha * (mid - self.slow_ema)
        self.fast_ema += self.fast_alpha * (mid - self.fast_ema)
        r = 0.0
        if self.last_mid and self.last_mid > 0:
            r = math.log(mid / self.last_mid) if mid > 0 else 0.0
        r2 = r * r
        self.var_fast += self.var_fast_alpha * (r2 - self.var_fast)
        self.var_slow += self.var_slow_alpha * (r2 - self.var_slow)
        self.last_mid = mid

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            return []

    def _decide(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        mid = obs.get("mid")

        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)
        has_bid = best_bid is not None and np.isfinite(best_bid) and best_bid > 0
        has_ask = best_ask is not None and np.isfinite(best_ask) and best_ask > 0
        if not has_bid:
            best_bid = mid - self.tick
        if not has_ask:
            best_ask = mid + self.tick
        best_bid = float(best_bid)
        best_ask = float(best_ask)
        spread = max(best_ask - best_bid, self.tick)

        self._update_stats(mid)

        equity = cash + pos * mid
        if self.start_equity is None:
            self.start_equity = equity
            self.peak_equity = equity
        self.peak_equity = max(self.peak_equity, equity)

        orders = []

        # Never be short: a family office does not run short books.
        if pos < 0:
            q = min(self.max_qty, -pos)
            orders.append({"side": "buy", "type": "limit",
                           "price": round(best_ask, 2), "qty": int(q)})
            return orders

        if step < self.warmup:
            return []

        # ---- Drawdown discipline ----
        capital_scale = max(self.max_pos * self.max_frac * self.slow_ema, 1e-9)
        drawdown = (self.peak_equity - equity) / capital_scale
        if drawdown > self.dd_limit and pos > 0 and step >= self.cooldown_until:
            self.cooldown_until = step + self.cooldown_steps
        in_cooldown = step < self.cooldown_until

        if in_cooldown:
            if pos > 0:
                # Orderly exit: lean on the bid passively when spread is tight,
                # take liquidity in small clips if drawdown is severe.
                q = min(self.clip, pos)
                if drawdown > 1.5 * self.dd_limit:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                else:
                    px = self._round_up(best_bid + self.tick) if spread > self.tick else best_ask
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(px, 2), "qty": int(q)})
            else:
                # Reset peak so re-entry is judged on fresh terms
                self.peak_equity = equity
            return orders

        # ---- Valuation and regime ----
        sigma_slow = math.sqrt(max(self.var_slow, 1e-12))
        sigma_fast = math.sqrt(max(self.var_fast, 1e-12))
        # deviation from fair value in units of a longer-horizon move
        horizon_sigma = max(sigma_slow * math.sqrt(50.0) * self.slow_ema, 2 * self.tick)
        z = (mid - self.slow_ema) / horizon_sigma

        vol_ratio = sigma_fast / max(sigma_slow, 1e-9)
        if vol_ratio > 2.0:
            regime_mult = 0.4
        elif vol_ratio > 1.5:
            regime_mult = 0.7
        else:
            regime_mult = 1.0

        # Avoid catching a falling knife: if the short trend is sharply below
        # the long trend, don't add beyond the core.
        trend = (self.fast_ema - self.slow_ema) / horizon_sigma
        falling = trend < -1.5

        core = self.core_frac * self.max_pos
        # value tilt: add when cheap, trim when rich
        tilt = -z * 0.15 * self.max_pos
        if falling and tilt > 0:
            tilt = 0.0
        target = core + tilt
        target = max(0.0, min(self.max_frac * self.max_pos, target))
        target *= regime_mult
        target = int(round(target))

        diff = target - pos
        if abs(diff) < self.rebalance_band:
            return []
        if step - self.last_trade_step < self.min_gap_steps:
            return []

        # ---- Patient execution via passive limits ----
        if diff > 0:
            q = min(self.clip, diff, self.max_pos - pos)
            if q <= 0:
                return []
            if spread > 2 * self.tick:
                px = best_bid + self.tick   # improve the bid by one tick, still passive
            else:
                px = best_bid
            px = min(self._round_down(px), self._round_down(best_ask - self.tick))
            # never pay above fair value for discretionary additions beyond core
            if pos >= core and px > self.slow_ema:
                return []
            orders.append({"side": "buy", "type": "limit",
                           "price": round(px, 2), "qty": int(q)})
        else:
            q = min(self.clip, -diff, pos)
            if q <= 0:
                return []
            if spread > 2 * self.tick:
                px = best_ask - self.tick
            else:
                px = best_ask
            px = max(self._round_up(px), self._round_up(best_bid + self.tick))
            orders.append({"side": "sell", "type": "limit",
                           "price": round(px, 2), "qty": int(q)})

        if orders:
            self.last_trade_step = step
        return orders[: self.max_orders]
