# Strategy: Short-horizon trend follower that rides breakouts in recent trade prices, combining a fast/slow EMA crossover on last-trade price with a Donchian-channel breakout and a volatility filter, entering with market orders in the direction of the move and making small nudges so it trades nearly every step.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.fast = None
        self.slow = None
        self.vol = None
        self.last_px = None
        self.breakout = 0.0
        self.last_pos = 0
        self.idle = 0
        self.prev_last_trade = None
        self.prev_mid = None

    def _clip_qty(self, q):
        return int(max(0, min(self.max_qty, q)))

    def on_tick(self, obs: dict) -> list:
        orders = []
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        tp = obs.get("trade_prices") or []

        if mid is None or not np.isfinite(mid) or mid <= 0:
            if bb and ba:
                mid = 0.5 * (bb + ba)
            else:
                return orders

        px = float(tp[-1]) if len(tp) > 0 else float(mid)
        # Blend last trade with mid to be robust when no new trades happen
        px = 0.7 * px + 0.3 * float(mid)

        if self.fast is None:
            self.fast = px
            self.slow = px
            self.vol = max(self.tick, 0.0005 * px)
            self.last_px = px
            self.prev_mid = mid

        ret = px - self.last_px
        self.vol = 0.94 * self.vol + 0.06 * max(abs(ret), 0.25 * self.tick)
        self.fast += 0.30 * (px - self.fast)
        self.slow += 0.06 * (px - self.slow)

        # Donchian breakout on recent trades (excluding the most recent few)
        self.breakout *= 0.85
        if len(tp) >= 12:
            window = np.asarray(tp[-25:-2], dtype=float)
            hi = float(window.max())
            lo = float(window.min())
            last = float(tp[-1])
            if last > hi + 0.5 * self.tick:
                self.breakout = min(1.5, self.breakout + 1.0)
            elif last < lo - 0.5 * self.tick:
                self.breakout = max(-1.5, self.breakout - 1.0)

        vol = max(self.vol, 1e-9)
        cross = (self.fast - self.slow) / (3.0 * vol)
        short_mom = (px - self.last_px) / vol
        signal = 0.8 * cross + 0.7 * self.breakout + 0.15 * short_mom
        target = int(round(self.max_pos * math.tanh(0.8 * signal)))
        target = max(-self.max_pos, min(self.max_pos, target))

        self.last_px = px
        self.prev_mid = mid

        # Idle tracking
        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        diff = target - pos
        n = 0
        if abs(diff) >= 3:
            # Aggressive entry with the trend
            remaining = abs(diff)
            side = "buy" if diff > 0 else "sell"
            # Up to two market orders per step to keep up with fast moves
            for _ in range(2):
                q = self._clip_qty(remaining)
                if q <= 0 or n >= self.max_orders:
                    break
                orders.append({"side": side, "type": "market", "qty": q})
                remaining -= q
                n += 1
        else:
            # Near target: nudge with the very-short-term direction to stay active
            if self.idle >= 1:
                if short_mom > 0.1:
                    side = "buy"
                elif short_mom < -0.1:
                    side = "sell"
                else:
                    side = "buy" if signal >= 0 else "sell"
                # Avoid pushing into limits
                if side == "buy" and pos >= self.max_pos:
                    side = "sell"
                if side == "sell" and pos <= -self.max_pos:
                    side = "buy"
                q = self._clip_qty(1 + int(np.random.randint(0, 2)))
                orders.append({"side": side, "type": "market", "qty": q})
                n += 1

        # Passive limit joined at touch in trend direction to add to position cheaply
        if bb and ba and np.isfinite(bb) and np.isfinite(ba) and ba > bb and n < self.max_orders:
            if signal > 0.3 and pos < self.max_pos:
                q = self._clip_qty(min(4, self.max_pos - pos))
                if q > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(float(bb), 2), "qty": q})
                    n += 1
            elif signal < -0.3 and pos > -self.max_pos:
                q = self._clip_qty(min(4, self.max_pos + pos))
                if q > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(float(ba), 2), "qty": q})
                    n += 1

        return orders
