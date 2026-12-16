# Strategy: Trades toward a target position set by a recency-weighted imbalance of buyer- versus seller-initiated trade volume, using limit or market orders, with a drawdown brake for risk control and a guaranteed minimum trading cadence.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Order-flow signal state
        self.decay = 0.92          # recency weighting within the trade window
        self.smooth = 0.0          # smoothed imbalance in [-1, 1]
        self.alpha = 0.5           # smoothing factor
        self.gain = 1.6            # imbalance -> target scaling

        # Activity tracking
        self.last_pos = None
        self.idle_steps = 0
        self.max_idle = 2          # force a trade after this many unchanged steps
        self.force_toggle = 1

        # Risk control (supporting role)
        self.peak_equity = None
        self.dd_limit = 150.0      # drawdown in cash units that triggers de-risking
        self.cooldown = 0
        self.cooldown_len = 30

    def _round_px(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _imbalance(self, vols):
        if vols is None or len(vols) == 0:
            return 0.0
        v = np.asarray(vols, dtype=float)
        v = v[np.isfinite(v)]
        n = len(v)
        if n == 0:
            return 0.0
        w = self.decay ** np.arange(n - 1, -1, -1, dtype=float)
        denom = float(np.sum(w * np.abs(v)))
        if denom <= 0:
            return 0.0
        return float(np.sum(w * v)) / denom

    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            return []

    def _decide(self, obs):
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        mid = obs.get("mid", None)
        best_bid = obs.get("best_bid", None)
        best_ask = obs.get("best_ask", None)

        if mid is None or not np.isfinite(mid):
            if best_bid is not None and best_ask is not None:
                mid = 0.5 * (best_bid + best_ask)
            else:
                return []
        mid = float(mid)

        # --- activity tracking ---
        if self.last_pos is None or pos != self.last_pos:
            self.idle_steps = 0
        else:
            self.idle_steps += 1
        self.last_pos = pos

        # --- risk control: drawdown brake ---
        equity = cash + pos * mid
        if self.peak_equity is None or equity > self.peak_equity:
            self.peak_equity = equity
        if self.peak_equity - equity > self.dd_limit and self.cooldown == 0:
            self.cooldown = self.cooldown_len
            self.peak_equity = equity  # reset reference after triggering
        risk_scale = 1.0
        if self.cooldown > 0:
            self.cooldown -= 1
            risk_scale = 0.4

        # --- order-flow signal ---
        imb = self._imbalance(obs.get("trade_volumes", []))
        self.smooth = (1 - self.alpha) * self.smooth + self.alpha * imb
        s = self.smooth

        raw_target = self.max_pos * math.tanh(self.gain * s) * risk_scale
        target = int(round(raw_target))
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        orders = []

        spread = obs.get("spread", None)
        if spread is None or not np.isfinite(spread):
            spread = (best_ask - best_bid) if (best_ask is not None and best_bid is not None) else 2 * self.tick
        wide = spread > 4 * self.tick

        if diff != 0:
            side = "buy" if diff > 0 else "sell"
            remaining = abs(diff)
            urgent = abs(diff) >= 4 or abs(s) > 0.35 or not wide
            n_orders = 0
            while remaining > 0 and n_orders < min(2, self.max_orders):
                q = min(remaining, self.max_qty)
                if urgent:
                    orders.append({"side": side, "type": "market", "qty": int(q)})
                else:
                    if side == "buy":
                        ref = best_bid if best_bid is not None else mid - spread / 2
                        px = self._round_px(ref + self.tick)
                        px = min(px, self._round_px(mid))
                    else:
                        ref = best_ask if best_ask is not None else mid + spread / 2
                        px = self._round_px(ref - self.tick)
                        px = max(px, self._round_px(mid))
                    orders.append({"side": side, "type": "limit", "price": float(px), "qty": int(q)})
                remaining -= q
                n_orders += 1

        # --- guaranteed activity: force a small market trade if idle ---
        if self.idle_steps >= self.max_idle and not any(o["type"] == "market" for o in orders):
            if diff != 0:
                fside = "buy" if diff > 0 else "sell"
            elif pos >= self.max_pos:
                fside = "sell"
            elif pos <= -self.max_pos:
                fside = "buy"
            else:
                # nudge in the direction of flow, alternating if flow is flat
                if abs(s) > 0.05:
                    fside = "buy" if s > 0 else "sell"
                else:
                    fside = "buy" if self.force_toggle > 0 else "sell"
                    self.force_toggle = -self.force_toggle
            orders = [o for o in orders if o["side"] == fside]
            orders.append({"side": fside, "type": "market", "qty": 2})

        return orders[: self.max_orders]
