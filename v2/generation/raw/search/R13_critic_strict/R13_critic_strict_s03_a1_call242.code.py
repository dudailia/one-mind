# Strategy: Medium-horizon (~90-step) Donchian channel trend follower that holds a position proportional to where the mid sits inside its recent high/low channel, goes to full size on fresh breakouts, scales conviction by trade-volume surges, and rebalances toward that target every step with passive or crossing limit orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.N = 90                 # channel lookback (steps)
        self.hist = []              # mid history
        self.ref_hist = []          # last trade price per step (band reference estimate)
        self.last_pos = 0
        self.idle = 0
        self.breakout_dir = 0
        self.breakout_age = 0

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _band(self, p):
        if self.ref_hist:
            ref = float(np.mean(self.ref_hist))
            lo, hi = ref * 0.955, ref * 1.045
            p = min(max(p, lo), hi)
        return self._rp(p)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0))
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []

        mid = obs.get("mid")
        if mid is None or not (mid == mid) or mid <= 0:
            if tp:
                mid = float(tp[-1])
            elif self.hist:
                mid = self.hist[-1]
            else:
                return []
        mid = float(mid)

        if tp:
            self.ref_hist.append(float(tp[-1]))
        else:
            self.ref_hist.append(mid)
        if len(self.ref_hist) > 300:
            self.ref_hist.pop(0)

        # idle tracking
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        prior = self.hist[-self.N:]
        self.hist.append(mid)
        if len(self.hist) > 400:
            self.hist.pop(0)

        # --- target position from channel ---
        target = 0.0
        if len(prior) >= 10:
            hi = max(prior)
            lo = min(prior)
            width = hi - lo
            if mid > hi:
                self.breakout_dir = 1
                self.breakout_age = 0
            elif mid < lo:
                self.breakout_dir = -1
                self.breakout_age = 0
            else:
                self.breakout_age += 1

            if width >= 3 * tick:
                x = (mid - lo) / width
                x = min(max(x, 0.0), 1.0)
                s = 2.0 * x - 1.0
                s = math.copysign(abs(s) ** 0.7, s)
                # recent breakout keeps full conviction for a while, decaying
                if self.breakout_dir != 0 and self.breakout_age < 30:
                    b = self.breakout_dir * (1.0 - self.breakout_age / 30.0)
                    if b * s >= 0:
                        s = math.copysign(max(abs(s), abs(b)), b)
                    else:
                        s = 0.5 * (s + b)
                # volume surge conviction
                conv = 0.8
                if len(tv) >= 20:
                    av = np.abs(np.asarray(tv, dtype=float))
                    recent = av[-10:].mean()
                    base = av.mean() + 1e-9
                    conv = min(max(0.5 + 0.5 * recent / base, 0.4), 1.2)
                target = s * conv * self.max_pos
            else:
                target = 0.0

        target = int(round(min(max(target, -self.max_pos), self.max_pos)))
        diff = target - pos

        # keep from going idle: if flat on target for a while, nudge with tiny rebalance
        if diff == 0 and self.idle >= 3:
            diff = 1 if pos <= 0 else -1
            if abs(pos + diff) > self.max_pos:
                diff = -diff

        if diff == 0:
            return []

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not bb or bb <= 0:
            bb = bids[0][0] if bids else mid - tick
        if not ba or ba <= 0:
            ba = asks[0][0] if asks else mid + tick
        bb, ba = float(bb), float(ba)
        spread = ba - bb

        side = "buy" if diff > 0 else "sell"
        need = abs(diff)
        if side == "buy":
            need = min(need, self.max_pos - pos)
        else:
            need = min(need, self.max_pos + pos)
        if need <= 0:
            return []

        aggressive = need >= 6 or self.idle >= 2
        orders = []
        if aggressive:
            px = ba if side == "buy" else bb
        else:
            if spread > 2 * tick:
                px = bb + tick if side == "buy" else ba - tick
            else:
                px = bb if side == "buy" else ba
        px = self._band(px)

        n = 0
        while need > 0 and n < min(self.max_orders, 4):
            q = min(need, self.max_qty)
            orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
            need -= q
            n += 1
        return orders
