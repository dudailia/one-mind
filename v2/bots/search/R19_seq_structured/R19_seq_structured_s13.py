# Strategy: Reads 5-level book resilience after mid moves (does the depth on the side the move consumed refill toward its normal level or stay depleted), FOLLOWING moves whose consumed side stays thin and FADING moves whose consumed side rebuilds, holding positions for roughly 10-30 steps via a smoothed continuously resized target.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.lookback = 6
        self.prev_mid = None
        self.vol = None              # EWMA of |mid change|
        self.bid_fast = None
        self.bid_slow = None
        self.ask_fast = None
        self.ask_slow = None
        self.a_fast = 0.25
        self.a_slow = 1.0 / 60.0
        self.a_vol = 1.0 / 40.0
        self.signal = 0.0            # smoothed target in [-1, 1]
        self.a_sig = 0.12
        self.n = 0

    def _depth(self, levels):
        tot = 0.0
        for lv in levels or []:
            try:
                tot += float(lv[1])
            except Exception:
                pass
        return tot

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)

        bd = self._depth(obs.get("bids"))
        ad = self._depth(obs.get("asks"))

        # depth EWMAs
        if self.bid_fast is None:
            self.bid_fast = self.bid_slow = max(bd, 1.0)
            self.ask_fast = self.ask_slow = max(ad, 1.0)
        else:
            self.bid_fast += self.a_fast * (bd - self.bid_fast)
            self.ask_fast += self.a_fast * (ad - self.ask_fast)
            self.bid_slow += self.a_slow * (bd - self.bid_slow)
            self.ask_slow += self.a_slow * (ad - self.ask_slow)

        # volatility of mid changes
        if self.prev_mid is not None:
            ch = abs(mid - self.prev_mid)
            if self.vol is None:
                self.vol = max(ch, self.tick)
            else:
                self.vol += self.a_vol * (ch - self.vol)
        self.prev_mid = mid

        self.mids.append(mid)
        if len(self.mids) > 64:
            self.mids = self.mids[-64:]
        self.n += 1

        raw = 0.0
        if len(self.mids) > self.lookback and self.vol is not None:
            v = max(self.vol, 0.5 * self.tick)
            move = mid - self.mids[-1 - self.lookback]
            m = move / (v * math.sqrt(self.lookback))

            # side consumed by the move: up-move eats asks, down-move eats bids
            if move > 0:
                refill = self.ask_fast / max(self.ask_slow, 1e-9)
                support = self.bid_fast / max(self.bid_slow, 1e-9)
            else:
                refill = self.bid_fast / max(self.bid_slow, 1e-9)
                support = self.ask_fast / max(self.ask_slow, 1e-9)
            d = math.log(max(refill, 1e-3))  # <0 depleted, >0 rebuilt

            # depleted consumed side -> follow; rebuilt consumed side -> fade
            raw = -math.tanh(m / 1.5) * math.tanh(3.0 * d)

            # lightly boost conviction when the trailing side's support is strong
            # (helps a follow) or thin (helps a fade)
            s = math.log(max(support, 1e-3))
            if raw * m > 0:   # following
                raw *= 1.0 + 0.5 * math.tanh(2.0 * s)
            else:             # fading
                raw *= 1.0 - 0.5 * math.tanh(2.0 * s)
            raw = max(-1.0, min(1.0, 1.6 * raw))

        self.signal += self.a_sig * (raw - self.signal)

        target = int(round(self.signal * self.max_pos))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos
        if diff == 0:
            return []

        orders = []
        side = "buy" if diff > 0 else "sell"
        qty_left = min(abs(diff), 2 * self.max_qty)

        if abs(diff) >= 2 or bb is None or ba is None:
            while qty_left > 0 and len(orders) < self.max_orders:
                q = min(qty_left, self.max_qty)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                qty_left -= q
        else:
            # small adjustment: rest passively at our touch
            px = float(bb) if side == "buy" else float(ba)
            if not np.isfinite(px) or px <= 0:
                orders.append({"side": side, "type": "market", "qty": 1})
            else:
                px = round(round(px / self.tick) * self.tick, 2)
                orders.append({"side": side, "type": "limit", "price": px, "qty": 1})
        return orders
