# Strategy: Reads the tape's trade-sign persistence (lag-1 autocorrelation of buy/sell initiator signs, size-ignored, vs its own slow norm) and follows the recent count-based sign direction when same-side runs are unusually persistent (order-splitting) but fades it when signs alternate more than usual, resizing smoothly toward a target held for roughly 15-40 steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.p_mean = 0.0
        self.p_var = 0.04
        self.n_obs = 0
        self.sig = 0.0
        self.alpha_norm = 0.01
        self.alpha_sig = 1.0 / 20.0
        # exponential weights over trade index (most recent last), half-life ~10 trades
        self.hl = 10.0

    def _signal(self, vols):
        v = np.asarray(vols, dtype=float)
        if v.size == 0:
            return None
        s = np.sign(v)
        s = s[s != 0]
        if s.size < 12:
            return None
        # lag-1 sign autocorrelation (persistence of initiator side)
        p = float(np.mean(s[1:] * s[:-1]))
        # count-based recent direction, size ignored
        n = s.size
        idx = np.arange(n, dtype=float)
        w = np.power(0.5, (n - 1 - idx) / self.hl)
        direction = float(np.sum(w * s) / np.sum(w))
        return p, direction

    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            pos = int(obs.get("position", 0))
            res = self._signal(obs.get("trade_volumes", []) or [])
            if res is not None:
                p, direction = res
                # update slow norm of persistence
                self.n_obs += 1
                a = max(self.alpha_norm, 1.0 / self.n_obs) if self.n_obs < 100 else self.alpha_norm
                d = p - self.p_mean
                self.p_mean += a * d
                self.p_var = (1 - a) * self.p_var + a * d * d
                sd = math.sqrt(max(self.p_var, 1e-4))
                z = (p - self.p_mean) / sd
                if self.n_obs < 30:
                    z *= self.n_obs / 30.0
                # persistent runs -> follow; unusually alternating -> fade
                gain = max(-1.0, min(2.0, 0.35 + 0.6 * z))
                raw = direction * gain
                self.sig += self.alpha_sig * (raw - self.sig)
            else:
                # no usable tape: let exposure decay slowly
                self.sig *= 0.97

            target = int(round(math.tanh(3.0 * self.sig) * self.max_pos))
            target = max(-self.max_pos, min(self.max_pos, target))
            diff = target - pos
            if diff == 0:
                return orders

            best_bid = obs.get("best_bid")
            best_ask = obs.get("best_ask")
            side = "buy" if diff > 0 else "sell"
            remaining = abs(diff)

            if remaining >= 3 or best_bid is None or best_ask is None:
                n_ord = 0
                while remaining > 0 and n_ord < min(2, self.max_orders):
                    q = min(self.max_qty, remaining)
                    orders.append({"side": side, "type": "market", "qty": int(q)})
                    remaining -= q
                    n_ord += 1
            else:
                # small adjustment: quote passively at the touch
                try:
                    bb = float(best_bid)
                    ba = float(best_ask)
                    if not (math.isfinite(bb) and math.isfinite(ba)) or bb <= 0 or ba <= 0:
                        raise ValueError
                    price = bb if side == "buy" else ba
                    price = round(round(price / self.tick) * self.tick, 2)
                    orders.append({"side": side, "type": "limit",
                                   "price": float(price), "qty": int(remaining)})
                except Exception:
                    orders.append({"side": side, "type": "market", "qty": int(remaining)})
        except Exception:
            return []
        return orders
