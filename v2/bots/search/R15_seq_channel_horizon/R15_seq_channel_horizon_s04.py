# Strategy: Builds a slowly smoothed, bias-corrected queue-imbalance score from the best-bid and best-ask sizes, holds a long or short regime chosen by that score for about 300-1500 steps with hysteresis, and moves toward a target position in small 1-3 share steps whose fine size follows the faster touch imbalance, with an equity-drawdown brake for risk.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # queue-imbalance statistics
        self.a_slow = 1.0 / 450.0
        self.a_fast = 0.15
        self.a_bias = 1.0 / 4000.0
        self.a_var = 1.0 / 800.0
        self.qi_bias = 0.0
        self.qi_var = 0.05
        self.qi_slow = 0.0
        self.qi_fast = 0.0
        self.n = 0

        # regime state
        self.regime = 0
        self.age = 0
        self.blocked = 0
        self.enter_z = 1.0
        self.flip_z = 1.2
        self.min_hold = 300
        self.max_hold = 1500

        # risk control
        self.last_mid = None
        self.vol = 0.0
        self.ep_peak = None
        self.risk_scale = 1.0

    def _touch_qi(self, obs):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        if not bids or not asks:
            return None
        try:
            bq = float(bids[0][1])
            aq = float(asks[0][1])
        except Exception:
            return None
        tot = bq + aq
        if tot <= 0:
            return None
        return (bq - aq) / tot

    def _start_regime(self, d, equity):
        self.regime = d
        self.age = 0
        self.ep_peak = equity
        self.risk_scale = 1.0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        qi = self._touch_qi(obs)
        mid = float(obs.get("mid", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)
        if qi is None or mid <= 0 or best_bid <= 0 or best_ask <= 0:
            return []

        # volatility (risk support only)
        if self.last_mid is not None:
            r = abs(mid - self.last_mid)
            self.vol = r if self.vol == 0.0 else 0.99 * self.vol + 0.01 * r
        self.last_mid = mid

        # update imbalance statistics
        self.n += 1
        if self.n == 1:
            self.qi_bias = qi
            self.qi_fast = qi
        self.qi_bias += self.a_bias * (qi - self.qi_bias)
        dq = qi - self.qi_bias
        self.qi_var += self.a_var * (dq * dq - self.qi_var)
        self.qi_slow += self.a_slow * (dq - self.qi_slow)
        self.qi_fast += self.a_fast * (dq - self.qi_fast)

        std_raw = math.sqrt(max(self.qi_var, 1e-6))
        ema_std = std_raw * math.sqrt(self.a_slow / (2.0 - self.a_slow))
        z = self.qi_slow / max(ema_std, 1e-6)
        warm = self.n >= 150

        equity = cash + pos * mid

        # regime logic with hysteresis
        if self.regime != 0:
            self.age += 1
        if self.blocked != 0 and abs(z) < 0.3:
            self.blocked = 0

        if warm:
            if self.regime == 0:
                if z > self.enter_z and self.blocked != 1:
                    self._start_regime(1, equity)
                elif z < -self.enter_z and self.blocked != -1:
                    self._start_regime(-1, equity)
            else:
                if self.age >= self.max_hold:
                    self.blocked = self.regime
                    self.regime = 0
                    self.age = 0
                elif self.age >= self.min_hold and z * self.regime < -self.flip_z:
                    self._start_regime(-self.regime, equity)
                elif self.age >= self.min_hold and z * self.regime < -0.2 and self.risk_scale < 1.0:
                    # weakened signal plus prior drawdown: step out
                    self.regime = 0
                    self.age = 0

        # drawdown brake on the current episode
        if self.regime != 0:
            if self.ep_peak is None or equity > self.ep_peak:
                self.ep_peak = equity
            vol = max(self.vol, self.tick * 0.5)
            limit = 3.0 * vol * math.sqrt(400.0) * 60.0
            if self.ep_peak - equity > limit and self.risk_scale > 0.3:
                self.risk_scale *= 0.5
                self.ep_peak = equity

        # target position
        fine = self.qi_fast / max(std_raw, 1e-6)
        fine = max(-2.5, min(2.5, fine))
        if self.regime != 0:
            strength = min(1.0, abs(z) / 3.0)
            core = self.regime * (40.0 + 45.0 * strength) * self.risk_scale
            target = core + 5.0 * fine
            # never let the fine term flip the side of the core holding
            if self.regime > 0:
                target = max(target, 5.0)
            else:
                target = min(target, -5.0)
        else:
            target = 4.0 * fine
        target = int(round(max(-self.max_pos, min(self.max_pos, target))))

        diff = target - pos
        if diff == 0:
            return []

        # small steps; bigger step only when far from target
        step = 1 if abs(diff) <= 3 else (2 if abs(diff) <= 15 else 3)
        qty = min(abs(diff), step, self.max_qty)
        if qty <= 0:
            return []

        if diff > 0:
            price = round(best_ask, 2)
            return [{"side": "buy", "type": "limit", "price": price, "qty": int(qty)}]
        else:
            price = round(best_bid, 2)
            return [{"side": "sell", "type": "limit", "price": price, "qty": int(qty)}]
