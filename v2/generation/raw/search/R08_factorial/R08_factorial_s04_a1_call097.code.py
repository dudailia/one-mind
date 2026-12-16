# Strategy: Follows a smoothed queue imbalance at the touch by steering its position toward a signal-proportional target, holding each directional position for about 10 to 50 steps and nudging the position whenever it has sat idle for a couple of steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Signal smoothing (EMA of touch queue imbalance)
        self.ema = 0.0
        self.alpha = 2.0 / (8.0 + 1.0)
        self.gain = 2.0          # imbalance -> fraction of max position
        self.deadband = 0.05     # tiny signals map to flat

        # Holding-period control
        self.min_hold = 10
        self.max_hold = 50
        self.cur_sign = 0
        self.sign_start = 0
        self.exiting = False

        # Activity control
        self.last_pos = 0
        self.idle = 0

    def _round_px(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            bids = obs.get("bids") or []
            asks = obs.get("asks") or []
            step = int(obs.get("step", 0))
            pos = int(obs.get("position", 0))

            # Track idleness
            if pos != self.last_pos:
                self.idle = 0
            else:
                self.idle += 1
            self.last_pos = pos

            if not bids or not asks:
                return []

            best_bid = float(bids[0][0])
            best_ask = float(asks[0][0])
            bq = float(bids[0][1])
            aq = float(asks[0][1])
            tot = bq + aq
            imb = (bq - aq) / tot if tot > 0 else 0.0

            # Smoothed signal
            self.ema += self.alpha * (imb - self.ema)
            sig = self.ema * self.gain
            if abs(self.ema) < self.deadband:
                sig = 0.0
            sig = max(-1.0, min(1.0, sig))
            target = int(round(sig * self.max_pos))

            # Track the sign of the held position
            s = (pos > 0) - (pos < 0)
            if s != self.cur_sign:
                self.cur_sign = s
                self.sign_start = step
                self.exiting = False
            held = step - self.sign_start

            if self.cur_sign != 0:
                tsign = (target > 0) - (target < 0)
                if held >= self.max_hold or self.exiting:
                    # Maximum holding period reached: flatten
                    self.exiting = True
                    target = 0
                elif held < self.min_hold and tsign != self.cur_sign:
                    # Too early to exit/reverse: keep a position in the same direction
                    target = self.cur_sign * max(1, abs(pos) - 2)

            target = max(-self.max_pos, min(self.max_pos, target))
            diff = target - pos
            orders = []

            if diff != 0:
                qty = min(self.max_qty, abs(diff))
                side = "buy" if diff > 0 else "sell"
                if abs(diff) >= 3 or self.idle >= 2:
                    orders.append({"side": side, "type": "market", "qty": int(qty)})
                else:
                    px = best_bid if side == "buy" else best_ask
                    orders.append({"side": side, "type": "limit",
                                   "price": self._round_px(px), "qty": int(qty)})
            elif self.idle >= 2:
                # Nudge to stay active: lean in the signal direction, or trim if at the limit
                if self.exiting or sig == 0.0:
                    d = -s if s != 0 else (1 if imb >= 0 else -1)
                else:
                    d = 1 if sig > 0 else -1
                    if abs(pos + d) > self.max_pos or (self.cur_sign != 0 and abs(pos) >= self.max_pos):
                        d = -s if s != 0 else d
                side = "buy" if d > 0 else "sell"
                orders.append({"side": side, "type": "market", "qty": 1})

            return orders[: self.max_orders]
        except Exception:
            return []
