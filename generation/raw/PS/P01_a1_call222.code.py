import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = params.get("tick_size", 0.01)
        self.max_pos = params.get("max_position", 100)
        self.max_qty = params.get("max_order_qty", 10)
        self.max_orders = params.get("max_orders_per_tick", 10)
        self.entry_price = None
        self.entry_side = 0
        self.last_pos = 0
        self.stop_ticks = 3
        self.take_ticks = 2
        self.hold_steps = 0
        self.max_hold = 40
        self.cooldown = 0

    def _flow(self, obs):
        v = obs.get("trade_volumes", []) or []
        if not v:
            return 0.0, 0.0
        recent = v[-8:]
        net = float(sum(recent))
        tot = float(sum(abs(x) for x in recent)) + 1e-9
        return net, net / tot

    def _imbalance(self, obs):
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []
        bq = sum(q for _, q in bids[:3])
        aq = sum(q for _, q in asks[:3])
        t = bq + aq
        if t <= 0:
            return 0.0
        return (bq - aq) / t

    def on_tick(self, obs: dict) -> list:
        orders = []
        tk = self.tick
        pos = int(obs.get("position", 0))
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if bb is None or ba is None or bb <= 0 or ba <= 0 or ba < bb:
            return orders
        mid = obs.get("mid", (bb + ba) / 2.0)

        # track entry price
        if pos == 0:
            self.entry_price = None
            self.hold_steps = 0
        else:
            if self.last_pos == 0 or (pos > 0) != (self.last_pos > 0):
                self.entry_price = mid
                self.hold_steps = 0
            elif abs(pos) > abs(self.last_pos) and self.entry_price is not None:
                w = abs(pos) - abs(self.last_pos)
                self.entry_price = (self.entry_price * abs(self.last_pos) + mid * w) / abs(pos)
            self.hold_steps += 1
        self.last_pos = pos

        if self.cooldown > 0:
            self.cooldown -= 1

        # exit logic: cut losers fast, take small winners
        if pos != 0 and self.entry_price is not None:
            pnl_ticks = ((mid - self.entry_price) if pos > 0 else (self.entry_price - mid)) / tk
            cut = pnl_ticks <= -self.stop_ticks
            stale = self.hold_steps >= self.max_hold
            if cut or stale:
                side = "sell" if pos > 0 else "buy"
                q = min(abs(pos), self.max_qty)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                if cut:
                    self.cooldown = 3
                return orders
            if pnl_ticks >= self.take_ticks:
                side = "sell" if pos > 0 else "buy"
                q = min(abs(pos), self.max_qty)
                px = ba if side == "sell" else bb
                # join the favorable side to exit passively at touch
                px = round(px, 2)
                orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
                return orders

        if self.cooldown > 0:
            # only work off inventory
            return orders

        net, ratio = self._flow(obs)
        imb = self._imbalance(obs)
        spread = ba - bb

        # who is panicking: aggressive one-way flow
        # sellers panicking -> buy the bid (provide liquidity to forced sellers)
        # buyers panicking -> sell the offer
        signal = 0
        if ratio < -0.5 and net < 0:
            signal = 1
        elif ratio > 0.5 and net > 0:
            signal = -1
        # book imbalance as a tiebreaker / mild signal
        if signal == 0:
            if imb > 0.4:
                signal = 1
            elif imb < -0.4:
                signal = -1

        # inventory skew: lean toward flat
        room_long = self.max_pos - pos
        room_short = self.max_pos + pos
        base_q = 4 if abs(pos) < 30 else 2

        if signal > 0 and room_long > 0 and pos < 50:
            q = int(min(base_q, self.max_qty, room_long))
            if q > 0:
                orders.append({"side": "buy", "type": "limit", "price": round(bb, 2), "qty": q})
            if pos < 0:
                # cover shorts at the bid too
                orders.append({"side": "buy", "type": "limit", "price": round(bb, 2),
                               "qty": int(min(abs(pos), self.max_qty))})
        elif signal < 0 and room_short > 0 and pos > -50:
            q = int(min(base_q, self.max_qty, room_short))
            if q > 0:
                orders.append({"side": "sell", "type": "limit", "price": round(ba, 2), "qty": q})
            if pos > 0:
                orders.append({"side": "sell", "type": "limit", "price": round(ba, 2),
                               "qty": int(min(abs(pos), self.max_qty))})
        else:
            # no read: quote both sides small when spread pays, flatten inventory first
            if spread >= 2 * tk - 1e-9:
                if pos <= 0 and room_long > 0:
                    orders.append({"side": "buy", "type": "limit", "price": round(bb, 2),
                                   "qty": int(min(2, room_long))})
                if pos >= 0 and room_short > 0:
                    orders.append({"side": "sell", "type": "limit", "price": round(ba, 2),
                                   "qty": int(min(2, room_short))})
            elif pos != 0:
                side = "sell" if pos > 0 else "buy"
                px = ba if pos > 0 else bb
                orders.append({"side": side, "type": "limit", "price": round(px, 2),
                               "qty": int(min(abs(pos), 3))})

        return orders[: self.max_orders]
