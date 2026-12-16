import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = params.get("tick_size", 0.01)
        self.max_pos = params.get("max_position", 100)
        self.max_qty = params.get("max_order_qty", 10)
        self.max_orders = params.get("max_orders_per_tick", 10)
        self.entry_step = None
        self.entry_side = 0
        self.entry_mid = None
        self.cooldown_until = -1
        self.max_hold = 3        # steps: "a heartbeat"
        self.imb_thresh = 0.35
        self.take_profit = 1.0   # ticks
        self.stop_loss = 2.0     # ticks

    def _imbalance(self, bids, asks):
        # weighted depth imbalance, nearer levels weigh more
        w = [1.0, 0.6, 0.35, 0.2, 0.1]
        bv = 0.0
        av = 0.0
        for i, (p, q) in enumerate(bids[:5]):
            bv += w[i] * q
        for i, (p, q) in enumerate(asks[:5]):
            av += w[i] * q
        tot = bv + av
        if tot <= 0:
            return 0.0
        return (bv - av) / tot

    def _flow(self, obs):
        vols = obs.get("trade_volumes", [])[-5:]
        if not vols:
            return 0.0
        s = float(sum(vols))
        a = float(sum(abs(v) for v in vols))
        return s / a if a > 0 else 0.0

    def on_tick(self, obs: dict) -> list:
        orders = []
        step = obs["step"]
        pos = int(obs["position"])
        bids = obs.get("bids", [])
        asks = obs.get("asks", [])
        if not bids or not asks:
            return orders
        mid = obs["mid"]
        spread = obs["spread"]

        # track holding time
        if pos == 0:
            self.entry_step = None
            self.entry_side = 0
            self.entry_mid = None
        elif self.entry_step is None or (pos > 0) != (self.entry_side > 0):
            self.entry_step = step
            self.entry_side = 1 if pos > 0 else -1
            self.entry_mid = mid

        imb = self._imbalance(bids, asks)
        flow = self._flow(obs)

        # --- exit logic: never hold long ---
        if pos != 0:
            held = step - self.entry_step if self.entry_step is not None else 0
            pnl_ticks = 0.0
            if self.entry_mid is not None:
                pnl_ticks = self.entry_side * (mid - self.entry_mid) / self.tick
            # signal flipped against us
            against = (pos > 0 and imb < -0.15) or (pos < 0 and imb > 0.15)
            if (held >= self.max_hold or pnl_ticks >= self.take_profit
                    or pnl_ticks <= -self.stop_loss or against):
                remaining = abs(pos)
                side = "sell" if pos > 0 else "buy"
                while remaining > 0 and len(orders) < self.max_orders:
                    q = min(remaining, self.max_qty)
                    orders.append({"side": side, "type": "market", "qty": int(q)})
                    remaining -= q
                self.cooldown_until = step + 1
                return orders

        # --- entry logic: take liquidity on imbalance ---
        if step < self.cooldown_until:
            return orders
        if spread > 3 * self.tick:
            return orders  # too expensive to cross

        score = imb + 0.15 * flow
        if abs(score) < self.imb_thresh:
            return orders

        # top-of-book thinness check on the side we take
        if score > 0:
            thin = asks[0][1]
            heavy = bids[0][1]
            side = "buy"
        else:
            thin = bids[0][1]
            heavy = asks[0][1]
            side = "sell"
        if heavy < thin:
            return orders

        room = self.max_pos - abs(pos) if (pos == 0 or (pos > 0) == (side == "buy")) else self.max_pos + abs(pos)
        if room <= 0:
            return orders
        strength = min(1.0, abs(score))
        qty = int(max(1, round(self.max_qty * strength)))
        qty = min(qty, self.max_qty, room)
        if qty > 0:
            orders.append({"side": side, "type": "market", "qty": int(qty)})
        return orders
