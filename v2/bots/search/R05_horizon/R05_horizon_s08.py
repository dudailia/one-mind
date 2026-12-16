# Strategy: Slow volatility-normalized EMA trend plus smoothed order-flow signal sets a target position held for hundreds to thousands of steps, approached in small increments with a gentle dither and passive/marketable limit orders so the position changes frequently.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Slow trend horizons (in steps)
        self.a_fast = 2.0 / (300 + 1.0)
        self.a_slow = 2.0 / (1200 + 1.0)
        self.a_var = 2.0 / (600 + 1.0)
        self.a_flow = 2.0 / (400 + 1.0)
        self.a_imb = 2.0 / (300 + 1.0)
        self.a_tgt = 2.0 / (120 + 1.0)

        self.ema_fast = None
        self.ema_slow = None
        self.var_ret = 1e-8
        self.flow = 0.0
        self.flow_var = 1.0
        self.imb = 0.0
        self.last_mid = None
        self.target = 0.0
        self.regime = 0.0

        self.last_pos = 0
        self.idle = 0
        self.warmup = 150

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        step = int(obs.get("step", 0))
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))

        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        if bb is None or ba is None or not np.isfinite(bb) or not np.isfinite(ba) or bb <= 0 or ba <= 0 or ba < bb:
            bb = mid - self.tick
            ba = mid + self.tick

        # Activity tracking
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # --- Update slow state ---
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
            self.last_mid = mid
        r = math.log(mid / self.last_mid) if self.last_mid > 0 else 0.0
        self.last_mid = mid
        self.var_ret += self.a_var * (r * r - self.var_ret)
        self.ema_fast += self.a_fast * (mid - self.ema_fast)
        self.ema_slow += self.a_slow * (mid - self.ema_slow)

        vols = obs.get("trade_volumes") or []
        if len(vols) > 0:
            v = np.asarray(vols[-20:], dtype=float)
            f = float(np.mean(v))
        else:
            f = 0.0
        self.flow += self.a_flow * (f - self.flow)
        self.flow_var += self.a_var * (f * f - self.flow_var)

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = sum(float(q) for _, q in bids[:5]) if bids else 0.0
        aq = sum(float(q) for _, q in asks[:5]) if asks else 0.0
        im = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0
        self.imb += self.a_imb * (im - self.imb)

        # --- Signal ---
        sig_ret = math.sqrt(max(self.var_ret, 1e-12))
        horizon_sd = sig_ret * math.sqrt(700.0) * mid
        trend = (self.ema_fast - self.ema_slow) / max(horizon_sd, 1e-9)
        flow_z = self.flow / math.sqrt(max(self.flow_var, 1e-9))
        signal = 1.0 * trend + 0.35 * flow_z + 0.5 * self.imb

        # Hysteresis on regime to keep holdings long-lived
        if signal > 0.35:
            self.regime = 1.0
        elif signal < -0.35:
            self.regime = -1.0
        elif abs(signal) < 0.08:
            self.regime *= 0.999

        strength = math.tanh(1.3 * abs(signal))
        raw_target = self.max_pos * 0.9 * (0.6 * self.regime + 0.4 * math.copysign(strength, signal))
        if step < self.warmup:
            raw_target *= step / float(self.warmup) * 0.3
        self.target += self.a_tgt * (raw_target - self.target)

        # Small dither so position is adjusted frequently around the slow target
        dither = 2.0 * math.sin(2.0 * math.pi * step / 9.0)
        desired = int(round(self.target + dither))
        lim = self.max_pos
        desired = max(-lim, min(lim, desired))

        diff = desired - pos
        if diff == 0 and self.idle >= 2:
            # Nudge toward target to keep actively adjusting
            diff = 1 if self.target > pos else -1
            if abs(pos + diff) > lim:
                diff = -diff

        orders = []
        if diff == 0:
            return orders

        side = "buy" if diff > 0 else "sell"
        n = abs(diff)
        spread = ba - bb

        aggressive = self.idle >= 2 or n >= 4
        if aggressive:
            qty = min(n, 4, self.max_qty)
            price = ba if side == "buy" else bb
            orders.append({"side": side, "type": "limit", "price": self._round(price), "qty": int(qty)})
            rest = min(n - qty, 2)
            if rest > 0:
                if side == "buy":
                    pp = bb + self.tick if spread > 1.5 * self.tick else bb
                else:
                    pp = ba - self.tick if spread > 1.5 * self.tick else ba
                orders.append({"side": side, "type": "limit", "price": self._round(pp), "qty": int(rest)})
        else:
            qty = min(n, 3, self.max_qty)
            if side == "buy":
                pp = bb + self.tick if spread > 1.5 * self.tick else bb
            else:
                pp = ba - self.tick if spread > 1.5 * self.tick else ba
            orders.append({"side": side, "type": "limit", "price": self._round(pp), "qty": int(qty)})

        return orders[: self.max_orders]
