# Strategy: Quote-resilience trader that tracks how long each best price survives (touch age) and how often each side of the touch churns, leans toward the side whose quote is firmer and longer-lived (patient liquidity acting as a floor or ceiling), and steps inventory toward a smoothed, normalised target.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_bid = None
        self.prev_ask = None
        self.bid_age = 0
        self.ask_age = 0

        self.churn_alpha = 2.0 / (30.0 + 1.0)
        self.bid_churn = 0.5
        self.ask_churn = 0.5

        self.sig_alpha = 0.3
        self.sig = 0.0
        self.var_alpha = 2.0 / (100.0 + 1.0)
        self.var = None
        self.n = 0

        self.last_pos = None
        self.idle = 0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)
        spread = float(obs.get("spread", 0.0) or 0.0)
        pos = int(obs.get("position", 0) or 0)
        step = int(obs.get("step", 0) or 0)

        if best_bid <= 0 or best_ask <= 0 or not math.isfinite(best_bid) or not math.isfinite(best_ask):
            return []
        if spread <= 0 or not math.isfinite(spread):
            spread = max(best_ask - best_bid, self.tick)

        if self.last_pos is None or pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        half = 0.5 * self.tick
        if self.prev_bid is not None:
            bid_changed = 1.0 if abs(best_bid - self.prev_bid) > half else 0.0
            ask_changed = 1.0 if abs(best_ask - self.prev_ask) > half else 0.0
            self.bid_age = 0 if bid_changed else self.bid_age + 1
            self.ask_age = 0 if ask_changed else self.ask_age + 1
            self.bid_churn += self.churn_alpha * (bid_changed - self.bid_churn)
            self.ask_churn += self.churn_alpha * (ask_changed - self.ask_churn)

            # firmer bid (older, less churn) -> bullish; firmer ask -> bearish
            raw = 0.5 * (math.log1p(min(self.bid_age, 200)) - math.log1p(min(self.ask_age, 200)))
            raw += 2.0 * (self.ask_churn - self.bid_churn)
            self.sig += self.sig_alpha * (raw - self.sig)
            if self.var is None:
                self.var = max(self.sig * self.sig, 1e-4)
            else:
                self.var += self.var_alpha * (self.sig * self.sig - self.var)
            self.n += 1
        self.prev_bid = best_bid
        self.prev_ask = best_ask

        if self.n < 20 or self.var is None:
            return []

        std = math.sqrt(max(self.var, 1e-6))
        z = self.sig / std
        target = int(round(self.max_pos * math.tanh(z / 1.2)))
        target = max(-self.max_pos, min(self.max_pos, target))

        orders = []
        diff = target - pos

        if abs(diff) >= 3:
            side = "buy" if diff > 0 else "sell"
            qty = min(self.max_qty, max(2, int(abs(diff) * 0.5)))
            orders.append({"side": side, "type": "market", "qty": int(qty)})
            rem = abs(diff) - qty
            if rem > 0:
                pq = min(self.max_qty, max(1, rem // 2))
                if side == "buy":
                    px = best_bid + (self.tick if spread > 1.5 * self.tick else 0.0)
                    px = min(px, best_ask - self.tick)
                else:
                    px = best_ask - (self.tick if spread > 1.5 * self.tick else 0.0)
                    px = max(px, best_bid + self.tick)
                orders.append({"side": side, "type": "limit",
                               "price": round(px, 2), "qty": int(pq)})
        elif diff != 0:
            side = "buy" if diff > 0 else "sell"
            if self.idle >= 2:
                orders.append({"side": side, "type": "market", "qty": int(abs(diff))})
            else:
                px = best_bid if side == "buy" else best_ask
                orders.append({"side": side, "type": "limit",
                               "price": round(px, 2), "qty": int(abs(diff))})
        else:
            if self.idle >= 2:
                if z > 0 and pos < self.max_pos:
                    side = "buy"
                elif z < 0 and pos > -self.max_pos:
                    side = "sell"
                elif pos != 0:
                    side = "sell" if pos > 0 else "buy"
                else:
                    side = "buy" if step % 2 == 0 else "sell"
                orders.append({"side": side, "type": "market", "qty": 1})
            else:
                if pos < self.max_pos:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(best_bid, 2), "qty": 1})
                if pos > -self.max_pos:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(best_ask, 2), "qty": 1})

        return orders[: self.max_orders]
