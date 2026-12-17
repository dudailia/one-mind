# Strategy: Position-lifecycle trader that runs long/short episodes of roughly 300-1500 steps, ramping exposure up, pyramiding or trimming by the mark-to-market P&L of its own inventory against its average entry, stretching or shortening each episode's life with that P&L, picking the next direction by win-stay/lose-shift on the finished episode, and breathing its size by 1-3 shares against each tick.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.dir = 0
        self.hold = 0
        self.ep_eq0 = 0.0
        self.avg = None
        self.last_pos = 0
        self.last_mid = None
        self.first_mid = None
        self.vol = self.tick
        self.idle = 0
        self.warm = 0
        self.horizon = 700.0
        self.size_cap = int(min(85, 0.85 * self.max_pos))

    def _orders(self, q, obs):
        out = []
        if q == 0:
            return out
        side = "buy" if q > 0 else "sell"
        n = abs(int(q))
        if side == "buy":
            px = obs.get("best_ask")
            book = obs.get("asks") or []
        else:
            px = obs.get("best_bid")
            book = obs.get("bids") or []
        while n > 0 and len(out) < self.max_orders:
            k = min(n, self.max_qty)
            if book and px is not None and px > 0 and math.isfinite(px):
                out.append({"side": side, "type": "limit",
                            "price": round(float(px), 2), "qty": int(k)})
            else:
                out.append({"side": side, "type": "market", "qty": int(k)})
            n -= k
        return out

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not math.isfinite(mid) or mid <= 0:
            if bb and ba:
                mid = 0.5 * (float(bb) + float(ba))
            else:
                return []
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        equity = cash + pos * mid

        if self.first_mid is None:
            self.first_mid = mid
        dm = 0.0 if self.last_mid is None else mid - self.last_mid
        self.vol = 0.97 * self.vol + 0.03 * abs(dm)
        vol = max(self.vol, 0.5 * self.tick)

        # Track average entry price of current inventory
        lp = self.last_pos
        if pos == 0:
            self.avg = None
        elif lp == 0 or (lp > 0) != (pos > 0) or self.avg is None:
            self.avg = mid
        elif abs(pos) > abs(lp):
            self.avg = (self.avg * abs(lp) + mid * (abs(pos) - abs(lp))) / abs(pos)

        if pos != lp:
            self.idle = 0
        else:
            self.idle += 1

        self.warm += 1
        if self.dir == 0:
            if self.warm < 15:
                self.last_pos = pos
                self.last_mid = mid
                return []
            d = mid - self.first_mid
            self.dir = 1 if d >= 0 else -1
            self.hold = 0
            self.ep_eq0 = equity
            self.horizon = 700.0

        self.hold += 1
        hold = self.hold

        # Normalized unrealized P&L of own inventory
        avg = self.avg if self.avg is not None else mid
        scale = vol * math.sqrt(min(hold, 400) + 10.0)
        u = self.dir * (mid - avg) / scale if pos != 0 else 0.0
        u = max(-5.0, min(5.0, u))

        # Episode life stretches with winners, shrinks with losers (smoothed)
        h_target = 750.0 + 750.0 * math.tanh(0.8 * u)
        h_target = max(300.0, min(1500.0, h_target))
        self.horizon = 0.98 * self.horizon + 0.02 * h_target
        H = self.horizon
        # Risk stop: deep adverse excursion -> start unwinding soon
        if pos != 0 and self.dir * (mid - avg) < -4.0 * scale:
            H = max(300.0, min(H, hold + 120.0))
            self.horizon = min(self.horizon, H)

        ramp = min(1.0, hold / 120.0)
        tail = max(0.0, min(1.0, (H - hold) / 200.0))
        size = self.size_cap * (0.55 + 0.45 * (0.5 + 0.5 * math.tanh(u)))
        target = int(round(self.dir * size * min(ramp, tail)))
        target = max(-self.max_pos, min(self.max_pos, target))

        # Episode end: flat after horizon, or hard limit
        if (hold >= H and hold >= 300 and abs(pos) <= 1) or hold >= 1600:
            pnl = equity - self.ep_eq0
            self.dir = self.dir if pnl > 0 else -self.dir
            self.hold = 0
            self.ep_eq0 = equity
            self.horizon = 700.0
            target = 0
            tail = 1.0

        diff = target - pos
        unwinding = tail < 0.35
        band = 1 if unwinding else 3
        q = 0
        if abs(diff) > band or (unwinding and diff != 0):
            q = int(math.copysign(min(3, abs(diff)), diff))
        else:
            # Inventory breathing: lean against each tick within the band
            if dm > 0.5 * self.tick:
                q = -1
            elif dm < -0.5 * self.tick:
                q = 1
            else:
                tv = obs.get("trade_volumes") or []
                s = 0
                if tv:
                    v = tv[-1]
                    s = 1 if v > 0 else (-1 if v < 0 else 0)
                if self.idle >= 1:
                    if s != 0:
                        q = -s
                    elif diff != 0:
                        q = 1 if diff > 0 else -1
                    else:
                        q = 1 if (pos - target) <= 0 else -1
            if q != 0 and abs(pos + q - target) > band:
                q = -q if abs(pos - q - target) <= band and self.idle >= 1 else 0
            if q == 0 and self.idle >= 2:
                if diff != 0:
                    q = 1 if diff > 0 else -1
                else:
                    q = -1 if self.dir > 0 else 1

        newp = pos + q
        if newp > self.max_pos:
            q = self.max_pos - pos
        elif newp < -self.max_pos:
            q = -self.max_pos - pos

        self.last_pos = pos
        self.last_mid = mid
        return self._orders(q, obs)
