# Strategy: Adaptive-Kalman innovation-whiteness trader that filters the mid with a local-level Kalman filter whose observation noise scales with the live spread, tracks the serial correlation of the filter's normalized innovations, rides recent innovations when they are positively autocorrelated (filter lagging) and fades them when negatively autocorrelated (noise overshoot), and steps toward a continuous target position using no trade-print information at all.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.x = None
        self.P = 1.0
        self.Q = None
        self.spread_ema = None

        self.innov = []
        self.c01 = 0.0
        self.c02 = 0.0
        self.c00 = 1.0
        self.decay = 0.98

        self.var_raw = 1.0
        self.last_pos = 0
        self.idle = 0
        self.n = 0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        self.n += 1
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        mid = float(obs.get("mid", 0.0) or 0.0)
        best_bid = float(obs.get("best_bid") or (bids[0][0] if bids else mid - self.tick))
        best_ask = float(obs.get("best_ask") or (asks[0][0] if asks else mid + self.tick))
        if mid <= 0:
            mid = 0.5 * (best_bid + best_ask)
        if mid <= 0:
            return []
        spread = float(obs.get("spread") or (best_ask - best_bid))
        spread = max(spread, self.tick)
        pos = int(obs.get("position", 0))

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        if self.spread_ema is None:
            self.spread_ema = spread
        else:
            self.spread_ema = 0.97 * self.spread_ema + 0.03 * spread

        # --- Kalman local-level filter, spread-adaptive observation noise ---
        R = (0.5 * spread) ** 2 * 0.5 + 1e-10
        if self.x is None:
            self.x = mid
            self.Q = (0.5 * self.tick) ** 2
            self.P = R
            return []

        P_pred = self.P + self.Q
        v = mid - self.x
        S = P_pred + R
        K = P_pred / S
        self.x = self.x + K * v
        self.P = (1.0 - K) * P_pred

        # adapt process noise to innovation magnitude (innovation-matching)
        ratio = (v * v) / S
        ratio = min(ratio, 10.0)
        self.Q *= math.exp(0.03 * (ratio - 1.0))
        q_lo = (0.05 * self.tick) ** 2
        q_hi = (20.0 * self.tick) ** 2
        self.Q = min(q_hi, max(q_lo, self.Q))

        e = v / math.sqrt(S)
        e = max(-5.0, min(5.0, e))

        # --- innovation whiteness (serial correlation) ---
        if len(self.innov) >= 1:
            self.c01 = self.decay * self.c01 + (1 - self.decay) * e * self.innov[-1]
        if len(self.innov) >= 2:
            self.c02 = self.decay * self.c02 + (1 - self.decay) * e * self.innov[-2]
        self.c00 = self.decay * self.c00 + (1 - self.decay) * e * e
        self.innov.append(e)
        if len(self.innov) > 20:
            self.innov.pop(0)

        rho = (self.c01 + 0.5 * self.c02) / (1.5 * self.c00 + 1e-9)
        rho = max(-1.0, min(1.0, rho))

        recent = self.innov[-5:]
        cum = sum(recent) / math.sqrt(len(recent))

        # regime-dependent reaction: ride when innovations persist, fade when they revert
        gain = math.tanh(6.0 * rho)
        resid_dev = (mid - self.x) / math.sqrt(self.P + R)
        raw = gain * cum - 0.25 * (1.0 - abs(gain)) * resid_dev
        # spread regime: shrink conviction when book is unusually wide
        wide = spread / max(self.spread_ema, self.tick)
        raw /= max(1.0, wide)
        raw = max(-6.0, min(6.0, raw))

        self.var_raw = 0.98 * self.var_raw + 0.02 * raw * raw
        z = raw / math.sqrt(self.var_raw + 1e-9)

        warm = min(1.0, self.n / 40.0)
        target = int(round(self.max_pos * math.tanh(0.7 * z) * warm))
        target = max(-self.max_pos, min(self.max_pos, target))

        # --- execution ---
        orders = []
        diff = target - pos
        if abs(diff) >= 4:
            q = min(abs(diff), self.max_qty)
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)})
        elif diff != 0:
            q = min(abs(diff), self.max_qty)
            if self.idle >= 2:
                orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)})
            elif diff > 0:
                orders.append({"side": "buy", "type": "limit", "price": round(best_bid, 2), "qty": int(q)})
            else:
                orders.append({"side": "sell", "type": "limit", "price": round(best_ask, 2), "qty": int(q)})
        else:
            if self.idle >= 3:
                d = 1 if z >= 0 else -1
                if abs(pos + d) > self.max_pos:
                    d = -d
                orders.append({"side": "buy" if d > 0 else "sell", "type": "market", "qty": 1})
            else:
                if z >= 0 and pos < self.max_pos:
                    orders.append({"side": "buy", "type": "limit", "price": round(best_bid, 2), "qty": 1})
                elif z < 0 and pos > -self.max_pos:
                    orders.append({"side": "sell", "type": "limit", "price": round(best_ask, 2), "qty": 1})

        return orders[: self.max_orders]
