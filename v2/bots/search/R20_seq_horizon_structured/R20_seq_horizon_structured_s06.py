# Strategy: Follows the slow-smoothed (~100-step) imbalance of resting depth in the DEEP order book (levels 2-5, ignoring the touch) relative to its long-run norm, holding the side the deep book persistently leans toward for about 50-300 steps, sizing by signal strength and rebalancing every step with touch-priced limits plus market orders for large gaps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.n = 0
        self.ema_f = None
        self.ema_s = None
        self.var = None
        self.dir = 0
        self.hold = 0
        self.cooldown = 0
        self.last_z = 0.0

    def _deep_imbalance(self, bids, asks):
        # weights for levels index 1..4 (touch excluded), increasing with depth
        w = [0.6, 0.9, 1.0, 1.0]
        B = 0.0
        A = 0.0
        for i in range(1, min(5, len(bids))):
            try:
                B += w[i - 1] * float(bids[i][1])
            except Exception:
                pass
        for i in range(1, min(5, len(asks))):
            try:
                A += w[i - 1] * float(asks[i][1])
            except Exception:
                pass
        if B + A <= 0:
            # fall back to a lightly weighted touch reading
            try:
                B = 0.3 * float(bids[0][1])
                A = 0.3 * float(asks[0][1])
            except Exception:
                return None
            if B + A <= 0:
                return None
        return (B - A) / (B + A)

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            bids = obs.get("bids") or []
            asks = obs.get("asks") or []
            pos = int(obs.get("position", 0))
            if not bids or not asks:
                return []
            best_bid = float(obs.get("best_bid", bids[0][0]))
            best_ask = float(obs.get("best_ask", asks[0][0]))
            if not (math.isfinite(best_bid) and math.isfinite(best_ask)) or best_ask <= best_bid:
                return []

            imb = self._deep_imbalance(bids, asks)
            if imb is None or not math.isfinite(imb):
                imb = self.ema_f if self.ema_f is not None else 0.0

            self.n += 1
            a_f = max(2.0 / 101.0, 1.0 / self.n)
            a_s = max(2.0 / 1001.0, 1.0 / self.n)
            a_v = max(2.0 / 501.0, 1.0 / self.n)
            if self.ema_f is None:
                self.ema_f = imb
                self.ema_s = imb
                self.var = 0.01
            else:
                self.ema_f += a_f * (imb - self.ema_f)
                self.ema_s += a_s * (imb - self.ema_s)
            dev = self.ema_f - self.ema_s
            self.var += a_v * (dev * dev - self.var)
            z = dev / math.sqrt(max(self.var, 1e-10))
            z = max(-5.0, min(5.0, z))
            self.last_z = z

            # --- regime state machine (holding ~50-300 steps) ---
            if self.cooldown > 0:
                self.cooldown -= 1
            if self.n >= 60:
                if self.dir == 0:
                    if self.cooldown == 0 and abs(z) > 1.0:
                        self.dir = 1 if z > 0 else -1
                        self.hold = 0
                else:
                    self.hold += 1
                    against = self.dir * z
                    if self.hold >= 50 and against < -1.2:
                        # strong, persistent flip of the deep book: reverse
                        self.dir = -self.dir
                        self.hold = 0
                    elif (self.hold >= 50 and against < -0.3) or self.hold >= 300:
                        self.dir = 0
                        self.hold = 0
                        self.cooldown = 15

            # --- target position ---
            if self.dir != 0:
                strength = min(1.0, max(0.0, self.dir * z) / 3.0)
                target = self.dir * (35.0 + 65.0 * strength)
            else:
                # small probing exposure while waiting for a regime
                target = 15.0 * math.tanh(z) if self.n >= 60 else 0.0
            target = int(round(max(-self.max_pos, min(self.max_pos, target))))

            gap = target - pos
            orders = []
            room_buy = self.max_pos - pos
            room_sell = self.max_pos + pos

            if abs(gap) >= 10:
                qty = min(abs(gap), self.max_qty)
                if gap > 0:
                    qty = min(qty, room_buy)
                    if qty > 0:
                        orders.append({"side": "buy", "type": "market", "qty": int(qty)})
                else:
                    qty = min(qty, room_sell)
                    if qty > 0:
                        orders.append({"side": "sell", "type": "market", "qty": int(qty)})
                # passive add-on in the same direction for the remainder
                rem = abs(gap) - qty
                if rem > 0:
                    rq = min(rem, self.max_qty)
                    if gap > 0 and room_buy - qty > 0:
                        orders.append({"side": "buy", "type": "limit",
                                       "price": self._round(best_bid),
                                       "qty": int(min(rq, room_buy - qty))})
                    elif gap < 0 and room_sell - qty > 0:
                        orders.append({"side": "sell", "type": "limit",
                                       "price": self._round(best_ask),
                                       "qty": int(min(rq, room_sell - qty))})
            else:
                buy_q = int(max(0, min(self.max_qty, 2 + gap, room_buy)))
                sell_q = int(max(0, min(self.max_qty, 2 - gap, room_sell)))
                # if the gap is moderate, step inside the spread to get filled
                spread = best_ask - best_bid
                bid_px = best_bid
                ask_px = best_ask
                if gap >= 4 and spread > 1.5 * self.tick:
                    bid_px = best_bid + self.tick
                if gap <= -4 and spread > 1.5 * self.tick:
                    ask_px = best_ask - self.tick
                if buy_q > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._round(bid_px), "qty": buy_q})
                if sell_q > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._round(ask_px), "qty": sell_q})

            return orders[: self.max_orders]
        except Exception:
            return []
