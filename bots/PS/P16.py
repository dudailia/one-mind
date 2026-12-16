import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = params.get("tick_size", 0.01)
        self.max_pos = params.get("max_position", 100)
        self.max_qty = params.get("max_order_qty", 10)
        self.max_orders = params.get("max_orders_per_tick", 10)
        self.ema = None
        self.ema_alpha = 0.05
        self.var_ema = None
        self.last_mid = None
        self.halt_until = -1

    def _r(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        orders = []
        step = obs["step"]
        mid = obs["mid"]
        pos = obs["position"]
        bb = obs["best_bid"]
        ba = obs["best_ask"]
        spread = max(obs["spread"], self.tick)

        if mid is None or mid != mid or mid <= 0:
            return orders

        # Fair value: slow EMA plus blend with recent trade prices
        if self.ema is None:
            self.ema = mid
        else:
            self.ema += self.ema_alpha * (mid - self.ema)
        fair = self.ema
        tp = obs.get("trade_prices") or []
        if len(tp) >= 5:
            fair = 0.7 * fair + 0.3 * float(np.mean(tp[-20:]))

        # Volatility estimate from mid changes
        if self.last_mid is not None:
            r = mid - self.last_mid
            if self.var_ema is None:
                self.var_ema = r * r
                big = False
            else:
                sd = math.sqrt(self.var_ema) + 1e-9
                big = abs(r) > 4.0 * max(sd, self.tick) and step > 20
                self.var_ema = 0.97 * self.var_ema + 0.03 * r * r
        else:
            big = False
        self.last_mid = mid
        sd = math.sqrt(self.var_ema) if self.var_ema else self.tick

        # Gap / unusually large move: cut risk and stand aside
        if big:
            self.halt_until = step + 8
        if step < self.halt_until:
            q = min(abs(pos), self.max_qty)
            if pos > 0 and q > 0:
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
            elif pos < 0 and q > 0:
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
            return orders

        # Also trim if price far from fair relative to vol (trend, not range)
        dev = mid - fair
        z = dev / max(sd, self.tick)
        if abs(z) > 6:
            q = min(abs(pos), self.max_qty)
            if pos > 0 and q > 0 and dev < 0:
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
            elif pos < 0 and q > 0 and dev > 0:
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
            return orders

        # Quote around fair, skewed by inventory (delta-hedge = mean-revert inventory)
        half = max(spread / 2.0, self.tick) + 0.5 * sd
        inv_skew = (pos / self.max_pos) * (half + self.tick) * 1.5
        # sell rallies / buy dips: lean toward fair value
        lean = -0.3 * dev
        center = mid + lean - inv_skew

        bid_px = min(center - half * 0.8, ba - self.tick)
        ask_px = max(center + half * 0.8, bb + self.tick)
        # join or improve inside the book when possible
        bid_px = min(max(bid_px, bb), ba - self.tick) if bid_px >= bb - 2 * self.tick else bid_px
        ask_px = max(min(ask_px, ba), bb + self.tick) if ask_px <= ba + 2 * self.tick else ask_px
        bid_px = self._r(bid_px)
        ask_px = self._r(ask_px)
        if bid_px >= ask_px:
            bid_px = self._r(ask_px - self.tick)

        # Sizes shrink as inventory grows
        room_buy = self.max_pos - pos
        room_sell = self.max_pos + pos
        scale = max(0.2, 1.0 - abs(pos) / self.max_pos)
        base = max(1, int(self.max_qty * scale))

        # Stronger on side that reduces inventory or fades the deviation
        buy_q = base
        sell_q = base
        if dev < -2 * self.tick:
            buy_q = min(self.max_qty, base + 3)
        if dev > 2 * self.tick:
            sell_q = min(self.max_qty, base + 3)
        if pos > 0:
            buy_q = max(1, int(buy_q * scale))
        elif pos < 0:
            sell_q = max(1, int(sell_q * scale))

        buy_q = int(min(buy_q, room_buy, self.max_qty))
        sell_q = int(min(sell_q, room_sell, self.max_qty))

        if buy_q > 0 and pos < self.max_pos * 0.9:
            orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": buy_q})
            # second layer one tick back
            if len(orders) < self.max_orders and buy_q > 2:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._r(bid_px - self.tick), "qty": max(1, buy_q // 2)})
        if sell_q > 0 and pos > -self.max_pos * 0.9:
            orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": sell_q})
            if len(orders) < self.max_orders and sell_q > 2:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._r(ask_px + self.tick), "qty": max(1, sell_q // 2)})

        # Hard inventory cap: flatten partially with market order
        if abs(pos) > 0.85 * self.max_pos and len(orders) < self.max_orders:
            side = "sell" if pos > 0 else "buy"
            orders.append({"side": side, "type": "market", "qty": int(min(5, self.max_qty))})

        return orders[: self.max_orders]
