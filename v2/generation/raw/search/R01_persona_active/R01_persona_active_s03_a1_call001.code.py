# Strategy: A thin-market broker who quietly bids into weakness and seller pressure to build a long book, then offers into buyer excitement and price stretch above the average, nudging with small market orders whenever the book sits still.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.ema_fast = None
        self.ema_slow = None
        self.var = None
        self.last_pos = 0
        self.idle = 0
        self.last_mid = None

    def _r(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            pos = int(obs.get("position", 0))
            mid = obs.get("mid", None)
            tp = list(obs.get("trade_prices", []) or [])
            tv = list(obs.get("trade_volumes", []) or [])
            if mid is None or not math.isfinite(mid) or mid <= 0:
                mid = tp[-1] if tp else self.last_mid
            if mid is None or mid <= 0:
                return []
            self.last_mid = mid

            bb = obs.get("best_bid", None)
            ba = obs.get("best_ask", None)
            if bb is None or not math.isfinite(bb) or bb <= 0:
                bb = mid - self.tick
            if ba is None or not math.isfinite(ba) or ba <= 0 or ba <= bb:
                ba = max(mid + self.tick, bb + self.tick)

            # trend / stretch
            if self.ema_fast is None:
                self.ema_fast = mid
                self.ema_slow = mid
                self.var = (mid * 0.002) ** 2
            self.ema_fast += 0.25 * (mid - self.ema_fast)
            self.ema_slow += 0.03 * (mid - self.ema_slow)
            dev = mid - self.ema_slow
            self.var += 0.05 * (dev * dev - self.var)
            sd = math.sqrt(max(self.var, (mid * 0.0005) ** 2))
            z = dev / sd

            # order flow: who is showing size
            recent = tv[-12:]
            tot = sum(abs(v) for v in recent)
            flow = (sum(recent) / tot) if tot > 0 else 0.0

            # positive s = weakness & sellers pushing -> patient buyer eats
            s = -0.7 * z - 0.9 * flow
            target = 30.0 + 70.0 * math.tanh(1.1 * s)
            target = int(max(-30, min(self.max_pos, round(target))))
            diff = target - pos

            # idle tracking
            if pos == self.last_pos:
                self.idle += 1
            else:
                self.idle = 0
            self.last_pos = pos

            room_buy = self.max_pos - pos
            room_sell = self.max_pos + pos
            n = 0

            def add(side, typ, qty, price=None):
                nonlocal room_buy, room_sell, n
                if n >= self.max_orders:
                    return
                qty = int(min(qty, self.max_q))
                if side == "buy":
                    qty = min(qty, room_buy)
                else:
                    qty = min(qty, room_sell)
                if qty <= 0:
                    return
                o = {"side": side, "type": typ, "qty": qty}
                if typ == "limit":
                    o["price"] = self._r(price)
                orders.append(o)
                n += 1
                if side == "buy":
                    room_buy -= qty
                else:
                    room_sell -= qty

            spread = ba - bb
            if diff > 0:
                # quiet accumulation: small clips on the bid, never showing size
                q = min(diff, 12)
                inside = bb + self.tick if spread > 2 * self.tick + 1e-9 else bb
                add("buy", "limit", (q + 1) // 2, inside)
                add("buy", "limit", q // 2, bb - self.tick)
                if diff > 35 and flow < -0.2:
                    add("buy", "market", 3)
                # still offer a little into any burst of buying
                if pos > 0 and flow > 0.4:
                    add("sell", "limit", 2, ba + self.tick)
            elif diff < 0:
                # sell into the excitement: offers where the eager buyers lift
                q = min(-diff, 14)
                add("sell", "limit", (q + 1) // 2, ba)
                add("sell", "limit", q // 2, ba + self.tick)
                if diff < -25 and flow > 0.2:
                    add("sell", "market", 4)
                if flow < -0.4:
                    add("buy", "limit", 2, bb - self.tick)
            else:
                add("buy", "limit", 2, bb)
                add("sell", "limit", 2, ba)

            # never sit still for long
            if self.idle >= 2:
                if diff != 0:
                    side = "buy" if diff > 0 else "sell"
                    add(side, "market", max(1, min(abs(diff), 3)))
                else:
                    side = "buy" if s > 0 else "sell"
                    add(side, "market", 2)
                self.idle = 0
        except Exception:
            return []
        return orders
