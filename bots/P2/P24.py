import math
import numpy as np


class Strategy:
    """
    Short-horizon statistical arbitrage: fade liquidity-driven stretches.
    Overreaction is the most reliable thing in finance.

    - Fair value: EMA of mid. Deviation measured in units of its own EWMA std (z-score).
    - Target position scales with -z, with a deadband near fair value and a hard cap.
    - Aggressive order-flow imbalance (liquidity demand) adds to the fade signal.
    - Risk controls: trend/regime filter shrinks size when the mean itself is moving,
      vol-spike scaling, a stop when deviation goes beyond what noise can explain,
      and per-tick turnover limits.
    - Execution: work toward target passively at the touch; cross the spread only
      when the gap to target is large and the signal is strong.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Signal parameters
        self.fast_alpha = 2.0 / (20 + 1)     # fair value EMA
        self.slow_alpha = 2.0 / (120 + 1)    # regime EMA
        self.var_alpha = 2.0 / (60 + 1)      # deviation variance
        self.ret_alpha = 2.0 / (60 + 1)      # return variance (short)
        self.ret_alpha_long = 2.0 / (400 + 1)
        self.warmup = 30

        self.entry_z = 0.6                   # deadband
        self.full_z = 2.5                    # full size at this deviation
        self.stop_z = 4.5                    # beyond this it's not noise
        self.flow_weight = 0.6               # weight of order-flow fade in z units

        self.ema_fast = None
        self.ema_slow = None
        self.prev_slow = None
        self.dev_var = None
        self.ret_var = None
        self.ret_var_long = None
        self.prev_mid = None
        self.n = 0
        self.stop_cooldown = 0
        self.stop_side = 0

    # ---------- helpers ----------
    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    @staticmethod
    def _valid(x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    def _update_stats(self, mid):
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
            self.prev_slow = mid
            self.dev_var = (self.tick * 2) ** 2
            self.ret_var = (self.tick) ** 2
            self.ret_var_long = (self.tick) ** 2
            self.prev_mid = mid
            return
        r = mid - self.prev_mid
        self.prev_mid = mid
        self.ret_var = (1 - self.ret_alpha) * self.ret_var + self.ret_alpha * r * r
        self.ret_var_long = (1 - self.ret_alpha_long) * self.ret_var_long + self.ret_alpha_long * r * r

        dev = mid - self.ema_fast
        self.dev_var = (1 - self.var_alpha) * self.dev_var + self.var_alpha * dev * dev

        self.ema_fast += self.fast_alpha * (mid - self.ema_fast)
        self.prev_slow = self.ema_slow
        self.ema_slow += self.slow_alpha * (mid - self.ema_slow)

    def _flow_signal(self, obs):
        vols = obs.get("trade_volumes") or []
        if not vols:
            return 0.0
        v = np.asarray(vols[-20:], dtype=float)
        if v.size == 0:
            return 0.0
        w = np.linspace(0.3, 1.0, v.size)
        net = float(np.sum(w * v))
        gross = float(np.sum(w * np.abs(v)))
        if gross <= 0:
            return 0.0
        return net / gross  # in [-1, 1], + means buyers demanding liquidity

    def _book_imbalance(self, obs):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = sum(float(q) for _, q in bids[:3]) if bids else 0.0
        aq = sum(float(q) for _, q in asks[:3]) if asks else 0.0
        if bq + aq <= 0:
            return 0.0
        return (bq - aq) / (bq + aq)

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))

        if not self._valid(mid):
            if self._valid(bb) and self._valid(ba):
                mid = 0.5 * (bb + ba)
            else:
                return []

        self._update_stats(mid)
        self.n += 1
        if self.stop_cooldown > 0:
            self.stop_cooldown -= 1

        if self.n < self.warmup:
            return []

        sd = math.sqrt(max(self.dev_var, 1e-12))
        sd = max(sd, self.tick)
        z = (mid - self.ema_fast) / sd

        # Liquidity demand pushes price; fade it. Book imbalance is a short-term
        # continuation signal, so dampen the fade when the book leans with the move.
        flow = self._flow_signal(obs)
        imb = self._book_imbalance(obs)
        signal = z + self.flow_weight * flow - 0.3 * imb

        # ---- sizing ----
        a = abs(signal)
        if a < self.entry_z:
            frac = 0.0
        else:
            frac = min(1.0, (a - self.entry_z) / (self.full_z - self.entry_z))
        target = -math.copysign(frac, signal) * self.max_pos

        # Regime filter: if the slow mean itself is drifting fast relative to noise,
        # the "average" is moving and fading is dangerous. Shrink.
        ret_sd = math.sqrt(max(self.ret_var, 1e-12))
        slope = (self.ema_slow - self.prev_slow)
        trend_strength = abs(self.ema_slow - self.ema_fast) / max(sd, 1e-9)
        slope_t = abs(slope) / max(ret_sd * self.slow_alpha * 3.0, 1e-9)
        trend_scale = 1.0 / (1.0 + 0.5 * max(0.0, trend_strength - 1.0) + 0.3 * max(0.0, slope_t - 1.0))
        # Don't shrink positions that agree with the slow trend
        if target != 0 and np.sign(target) == np.sign(slope) and slope != 0:
            trend_scale = max(trend_scale, 0.8)
        target *= trend_scale

        # Vol spike: scale down when short-term vol well above long-term
        vol_ratio = math.sqrt(self.ret_var / max(self.ret_var_long, 1e-12))
        if vol_ratio > 1.5:
            target *= max(0.3, 1.5 / vol_ratio)

        # Stop: deviation beyond what noise explains -> flatten and stand aside on that side
        if abs(z) > self.stop_z:
            losing = (pos > 0 and z < 0) or (pos < 0 and z > 0)
            if losing or pos == 0:
                self.stop_cooldown = 25
                self.stop_side = int(np.sign(-z))  # side we would have faded into
            target = 0.0
        if self.stop_cooldown > 0 and self.stop_side != 0:
            if np.sign(target) == self.stop_side:
                target = 0.0

        # Wide-spread guard: costly to trade, be passive and smaller
        spread = obs.get("spread")
        if not self._valid(spread) and self._valid(bb) and self._valid(ba):
            spread = ba - bb
        if not self._valid(spread):
            spread = self.tick
        if spread > max(6 * self.tick, 4 * sd):
            target *= 0.5

        target = int(round(max(-self.max_pos, min(self.max_pos, target))))
        diff = target - pos

        orders = []
        if diff == 0:
            return orders

        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)
        # Per-tick turnover cap: diversify entries through time
        remaining = min(remaining, self.max_qty * min(self.max_orders, 4))

        urgent = (abs(diff) >= 40 and a > self.full_z) or (
            self.stop_cooldown == 25 and pos != 0
        ) or (target == 0 and abs(z) > self.stop_z)

        if urgent:
            mq = min(remaining, 2 * self.max_qty)
            while mq > 0 and len(orders) < self.max_orders:
                q = min(self.max_qty, mq)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                mq -= q
                remaining -= q

        # Passive working: join the touch, improve by a tick if spread allows,
        # and ladder a second level a tick behind.
        if remaining > 0:
            if side == "buy":
                if self._valid(bb):
                    px = bb + self.tick if spread > 2 * self.tick + 1e-9 else bb
                else:
                    px = mid - self.tick
                px = min(px, (ba - self.tick) if self._valid(ba) else px)
                step_dir = -1.0
            else:
                if self._valid(ba):
                    px = ba - self.tick if spread > 2 * self.tick + 1e-9 else ba
                else:
                    px = mid + self.tick
                px = max(px, (bb + self.tick) if self._valid(bb) else px)
                step_dir = 1.0

            level = 0
            while remaining > 0 and len(orders) < self.max_orders and level < 4:
                q = min(self.max_qty, remaining)
                p = self._round(px + step_dir * level * self.tick)
                if p > 0:
                    orders.append({"side": side, "type": "limit", "price": p, "qty": int(q)})
                remaining -= q
                level += 1

        return orders
