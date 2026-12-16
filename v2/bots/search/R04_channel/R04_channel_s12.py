# Strategy: Trade toward a target position set by the smoothed bid/ask queue imbalance at the touch, using market orders for strong or large signals and passive touch quotes otherwise, with forced small trades to avoid idling and a drawdown-based risk scaler.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.ema = 0.0
        self.alpha = 0.35
        self.last_pos = None
        self.idle = 0
        self.peak_equity = None
        self.risk_scale = 1.0
        self.cooldown = 0

    def _clip_buy(self, qty, pos):
        room = self.max_pos - pos
        return int(max(0, min(qty, self.max_qty, room)))

    def _clip_sell(self, qty, pos):
        room = self.max_pos + pos
        return int(max(0, min(qty, self.max_qty, room)))

    def on_tick(self, obs: dict) -> list:
        try:
            bids = obs.get("bids") or []
            asks = obs.get("asks") or []
            pos = int(obs.get("position", 0))
            cash = float(obs.get("cash", 0.0))

            if self.last_pos is None:
                self.last_pos = pos
            if pos == self.last_pos:
                self.idle += 1
            else:
                self.idle = 0
            self.last_pos = pos

            if not bids or not asks:
                return []

            best_bid = float(bids[0][0])
            best_ask = float(asks[0][0])
            bq = float(bids[0][1])
            aq = float(asks[0][1])
            mid = 0.5 * (best_bid + best_ask)
            spread = best_ask - best_bid

            # --- Risk control: drawdown-based scaling ---
            equity = cash + pos * mid
            if self.peak_equity is None or equity > self.peak_equity:
                self.peak_equity = equity
            dd = self.peak_equity - equity
            dd_limit = max(5.0, 0.02 * mid * self.max_pos)
            if dd > dd_limit and self.cooldown == 0:
                self.cooldown = 50
                self.peak_equity = equity
            if self.cooldown > 0:
                self.cooldown -= 1
                self.risk_scale = 0.4
            else:
                self.risk_scale = 1.0

            # --- Core signal: queue imbalance at the touch ---
            tot = bq + aq
            raw = (bq - aq) / tot if tot > 0 else 0.0
            self.ema = (1.0 - self.alpha) * self.ema + self.alpha * raw
            signal = 0.6 * raw + 0.4 * self.ema

            if abs(signal) < 0.08:
                target = 0
            else:
                s = max(-1.0, min(1.0, 1.6 * signal))
                target = int(round(self.max_pos * self.risk_scale * s))
            target = max(-self.max_pos, min(self.max_pos, target))

            diff = target - pos
            orders = []
            wide = spread > 3.0 * self.tick + 1e-12
            strong = abs(raw) > 0.6

            if diff != 0:
                if diff > 0:
                    q = self._clip_buy(abs(diff), pos)
                    if q > 0:
                        if (abs(diff) >= 10 or strong) and not wide:
                            orders.append({"side": "buy", "type": "market", "qty": q})
                        else:
                            px = best_bid + self.tick if spread > self.tick + 1e-12 else best_bid
                            px = round(min(px, best_ask - self.tick) if spread > self.tick + 1e-12 else px, 2)
                            orders.append({"side": "buy", "type": "limit", "price": px, "qty": q})
                else:
                    q = self._clip_sell(abs(diff), pos)
                    if q > 0:
                        if (abs(diff) >= 10 or strong) and not wide:
                            orders.append({"side": "sell", "type": "market", "qty": q})
                        else:
                            px = best_ask - self.tick if spread > self.tick + 1e-12 else best_ask
                            px = round(max(px, best_bid + self.tick) if spread > self.tick + 1e-12 else px, 2)
                            orders.append({"side": "sell", "type": "limit", "price": px, "qty": q})

            # --- Activity guarantee: force a small trade if idle ---
            if self.idle >= 2 and not any(o["type"] == "market" for o in orders):
                if diff != 0:
                    d = 1 if diff > 0 else -1
                elif raw != 0:
                    d = 1 if raw > 0 else -1
                elif pos != 0:
                    d = -1 if pos > 0 else 1
                else:
                    d = 1 if np.random.rand() < 0.5 else -1
                if d > 0 and pos >= self.max_pos:
                    d = -1
                elif d < 0 and pos <= -self.max_pos:
                    d = 1
                qty = max(1, min(3, abs(diff) if diff != 0 else 2))
                if d > 0:
                    q = self._clip_buy(qty, pos)
                    if q > 0:
                        orders = [o for o in orders if o["side"] != "buy"]
                        orders.append({"side": "buy", "type": "market", "qty": q})
                else:
                    q = self._clip_sell(qty, pos)
                    if q > 0:
                        orders = [o for o in orders if o["side"] != "sell"]
                        orders.append({"side": "sell", "type": "market", "qty": q})

            return orders[: self.max_orders]
        except Exception:
            return []
