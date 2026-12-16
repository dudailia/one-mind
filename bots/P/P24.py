import math
import numpy as np


class Strategy:
    """
    Short-horizon statistical arbitrage: fade liquidity-driven stretches.

    Fair value is an exponentially weighted average of the mid. The deviation
    from that average is standardized by its own running volatility (a z-score).
    Target inventory is proportional to the negative z-score, so we sell
    stretches above the mean and buy stretches below, sized by how far price
    has deviated. Aggressive one-sided signed volume (liquidity demand) is
    faded as well.

    Risk controls:
      - a deadband on small deviations,
      - a cap on target exposure,
      - a slow-trend filter that shrinks size when the "noise" looks like drift,
      - a volatility-spike haircut,
      - a stop that flattens when a deviation becomes extreme against us.

    Execution is mostly passive. We work orders at the touch, or improve by a
    tick when the spread is wide, and cross only when we are far from target
    or need to cut risk.

    "Overreaction is the most reliable thing in finance."
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Fast mean (reversion anchor) and slow mean (trend filter)
        self.fast_hl = 25.0
        self.slow_hl = 200.0
        self.a_fast = 1.0 - math.exp(math.log(0.5) / self.fast_hl)
        self.a_slow = 1.0 - math.exp(math.log(0.5) / self.slow_hl)
        self.a_var = 1.0 - math.exp(math.log(0.5) / 60.0)
        self.a_ret = 1.0 - math.exp(math.log(0.5) / 40.0)
        self.a_ret_long = 1.0 - math.exp(math.log(0.5) / 400.0)

        self.fast = None
        self.slow = None
        self.dev_var = None
        self.ret_var = None
        self.ret_var_long = None
        self.last_mid = None
        self.n = 0

        # Signal parameters
        self.z_entry = 0.6     # deadband: below this, no new exposure
        self.z_full = 2.5      # z at which we are at full size
        self.z_stop = 4.5      # beyond this, deviation is not noise -> cut
        self.flow_weight = 0.35
        self.target_frac = 0.85  # never use the entire limit
        self.warmup = 30
        self.stop_cooldown = 0

    # ------------------------------------------------------------------ #
    def _update_stats(self, mid):
        if self.fast is None:
            self.fast = mid
            self.slow = mid
            self.dev_var = (self.tick * 2) ** 2
            self.ret_var = (self.tick) ** 2
            self.ret_var_long = self.ret_var
            self.last_mid = mid
            return
        r = mid - self.last_mid
        self.last_mid = mid
        self.ret_var += self.a_ret * (r * r - self.ret_var)
        self.ret_var_long += self.a_ret_long * (r * r - self.ret_var_long)
        dev = mid - self.fast
        self.dev_var += self.a_var * (dev * dev - self.dev_var)
        self.fast += self.a_fast * (mid - self.fast)
        self.slow += self.a_slow * (mid - self.slow)

    def _flow_signal(self, obs):
        vols = obs.get("trade_volumes") or []
        if not vols:
            return 0.0
        v = np.asarray(vols[-20:], dtype=float)
        tot = np.sum(np.abs(v))
        if tot <= 0:
            return 0.0
        # Weight recent trades more heavily
        w = np.linspace(0.5, 1.0, len(v))
        imb = float(np.sum(w * v) / np.sum(w * np.abs(v)))
        return imb  # in [-1, 1], positive = aggressive buying

    # ------------------------------------------------------------------ #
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

        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        if best_bid is None or best_ask is None or not np.isfinite(best_bid) \
                or not np.isfinite(best_ask) or best_ask <= best_bid:
            best_bid = mid - self.tick
            best_ask = mid + self.tick
        spread = best_ask - best_bid

        self._update_stats(mid)
        self.n += 1

        if self.n < self.warmup:
            return []

        sd = math.sqrt(max(self.dev_var, 1e-12))
        sd = max(sd, self.tick)
        z = (mid - self.fast) / sd

        # Liquidity demand: aggressive one-sided flow gets faded
        flow = self._flow_signal(obs)
        score = z + self.flow_weight * flow * min(abs(z) + 0.5, 1.5)

        # ---- risk scaling ----
        scale = 1.0
        # Trend filter: if the fast mean drifts far from the slow mean, the
        # "stretch" may be a regime move. Shrink size accordingly.
        trend = (self.fast - self.slow) / sd
        if abs(trend) > 1.5:
            scale *= max(0.3, 1.5 / abs(trend))
        # Volatility spike: short-term vol well above long-term vol
        if self.ret_var_long > 0:
            vr = math.sqrt(self.ret_var / self.ret_var_long)
            if vr > 1.8:
                scale *= max(0.35, 1.8 / vr)

        # ---- target position ----
        if self.stop_cooldown > 0:
            self.stop_cooldown -= 1

        cap = self.target_frac * self.max_pos * scale
        a = abs(score)
        if a < self.z_entry:
            # Inside the deadband: let inventory decay toward flat
            target = pos * 0.85
            if abs(target) < 3:
                target = 0.0
        else:
            frac = min(1.0, (a - self.z_entry) / (self.z_full - self.z_entry))
            target = -math.copysign(frac * cap, score)

        stop_now = False
        if abs(z) > self.z_stop:
            # Extreme deviation: if we're positioned against the move, cut it
            if (z > 0 and pos < 0) or (z < 0 and pos > 0):
                stop_now = True
                self.stop_cooldown = 40
            target = 0.0
        if self.stop_cooldown > 0 and not stop_now:
            # After a stop, trade small until the dust settles
            target = max(-0.3 * cap, min(0.3 * cap, target))

        target = int(round(max(-self.max_pos, min(self.max_pos, target))))
        diff = target - pos

        orders = []
        if diff == 0:
            return orders

        side = "buy" if diff > 0 else "sell"
        need = abs(diff)

        # ---- execution ----
        # Cross the spread when far from target or stopping out; otherwise
        # work passively (we are the liquidity provider the noise pays).
        aggressive_qty = 0
        if stop_now:
            aggressive_qty = need
        elif need > 40:
            aggressive_qty = need - 30
        elif a > self.z_full + 0.5 and need > 15:
            aggressive_qty = need // 3

        n_orders = 0
        while aggressive_qty > 0 and n_orders < self.max_orders:
            q = min(self.max_qty, aggressive_qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            aggressive_qty -= q
            need -= q
            n_orders += 1

        if need <= 0 or n_orders >= self.max_orders:
            return orders

        # Passive pricing: improve by a tick when the spread is wide, else join
        wide = spread > 2.5 * self.tick
        if side == "buy":
            px = best_bid + self.tick if wide else best_bid
            px = min(px, best_ask - self.tick)
            # Never pay above fair value for a reversion trade
            px = min(px, max(self.fast, best_bid))
        else:
            px = best_ask - self.tick if wide else best_ask
            px = max(px, best_bid + self.tick)
            px = max(px, min(self.fast, best_ask))
        px = round(round(px / self.tick) * self.tick, 2)

        # Ladder: first slice at the touch, remainder one tick deeper
        levels = [px, round(px - self.tick, 2) if side == "buy" else round(px + self.tick, 2)]
        li = 0
        while need > 0 and n_orders < self.max_orders:
            q = min(self.max_qty, need)
            p = levels[min(li // 2, 1)]
            if p > 0:
                orders.append({"side": side, "type": "limit", "price": float(p), "qty": int(q)})
                n_orders += 1
            need -= q
            li += 1

        return orders
