# Strategy: Volatility-normalised trend follower that enters on breakouts of a 120-step price range confirmed by a fast/slow EMA spread, holds the trend for roughly 50-300 steps with a chandelier trailing stop, sizes the position by trend strength, and works inventory passively at the touch.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.hist = []
        self.ema_f = None
        self.ema_s = None
        self.af = 2.0 / 31.0
        self.as_ = 2.0 / 151.0
        self.d = 0
        self.entry_step = 0
        self.entry_px = 0.0
        self.best_px = 0.0
        self.flat_since = 0
        self.block_dir = 0
        self.block_until = -1
        self.seeded = False

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _update_ema(self, x):
        if self.ema_f is None:
            self.ema_f = x
            self.ema_s = x
        else:
            self.ema_f += self.af * (x - self.ema_f)
            self.ema_s += self.as_ * (x - self.ema_s)

    def _enter(self, d, step, mid):
        self.d = d
        self.entry_step = step
        self.entry_px = mid
        self.best_px = mid

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        mid = obs.get("mid", None)
        tp = obs.get("trade_prices", []) or []

        if mid is None or not (mid == mid) or mid <= 0:
            if len(tp) > 0:
                mid = float(tp[-1])
            elif self.hist:
                mid = self.hist[-1]
            else:
                return []
        mid = float(mid)

        if not self.seeded:
            self.seeded = True
            for p in tp[:-1]:
                try:
                    pf = float(p)
                except Exception:
                    continue
                if pf > 0:
                    self.hist.append(pf)
                    self._update_ema(pf)

        self.hist.append(mid)
        self._update_ema(mid)
        if len(self.hist) > 500:
            self.hist = self.hist[-500:]

        bb = obs.get("best_bid", None)
        ba = obs.get("best_ask", None)
        if bb is None or not (bb == bb) or bb <= 0:
            bb = mid - self.tick
        if ba is None or not (ba == ba) or ba <= 0:
            ba = mid + self.tick
        bb = float(bb)
        ba = float(ba)
        if ba <= bb:
            ba = bb + self.tick

        n = len(self.hist)
        target = 0

        if n >= 40:
            arr = np.asarray(self.hist[-200:], dtype=float)
            diffs = np.diff(arr)
            sig = float(np.std(diffs[-100:])) if len(diffs) > 1 else self.tick
            sig = max(sig, 0.5 * self.tick)
            trend = (self.ema_f - self.ema_s) / (sig * math.sqrt(75.0))

            lb = min(120, n - 1)
            window = arr[-lb - 1:-1] if lb < len(arr) else arr[:-1]
            hi = float(np.max(window))
            lo = float(np.min(window))

            trail = 3.5 * sig * math.sqrt(40.0)
            hard = 6.0 * sig * math.sqrt(40.0)

            # Manage open trend
            if self.d != 0:
                if self.d == 1:
                    self.best_px = max(self.best_px, mid)
                else:
                    self.best_px = min(self.best_px, mid)
                held = step - self.entry_step
                pnl_move = (mid - self.entry_px) * self.d
                exit_now = False
                if pnl_move < -hard:
                    exit_now = True
                elif held >= 50:
                    if self.d == 1 and mid < self.best_px - trail:
                        exit_now = True
                    elif self.d == -1 and mid > self.best_px + trail:
                        exit_now = True
                    elif self.d * trend < -0.25:
                        exit_now = True
                    elif held >= 300:
                        exit_now = True
                        self.block_dir = self.d
                        self.block_until = step + 30
                if exit_now:
                    old = self.d
                    rev_break = (old == 1 and mid < lo) or (old == -1 and mid > hi)
                    if rev_break or old * trend < -0.6:
                        self._enter(-old, step, mid)
                    else:
                        self.d = 0
                        self.flat_since = step

            # Look for new trend
            if self.d == 0:
                cand = 0
                if mid > hi and trend > 0.2:
                    cand = 1
                elif mid < lo and trend < -0.2:
                    cand = -1
                elif step - self.flat_since > 60 and abs(trend) > 0.5:
                    cand = 1 if trend > 0 else -1
                if cand != 0 and not (cand == self.block_dir and step < self.block_until):
                    self._enter(cand, step, mid)

            if self.d != 0:
                strength = self.d * trend
                if strength >= 0:
                    size = 30.0 + 70.0 * min(1.0, strength / 1.5)
                else:
                    size = 25.0
                target = int(round(self.d * size))
                target = max(-self.max_pos, min(self.max_pos, target))

        orders = []
        diff = target - pos
        spread = ba - bb
        if diff > 0:
            q = min(abs(diff), self.max_qty)
            if abs(diff) >= 12:
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
                rem = min(abs(diff) - q, self.max_qty)
                if rem > 0:
                    orders.append({"side": "buy", "type": "limit", "price": self._rp(bb), "qty": int(rem)})
            else:
                px = bb + self.tick if spread > 1.5 * self.tick else bb
                orders.append({"side": "buy", "type": "limit", "price": self._rp(px), "qty": int(q)})
        elif diff < 0:
            q = min(abs(diff), self.max_qty)
            if abs(diff) >= 12:
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                rem = min(abs(diff) - q, self.max_qty)
                if rem > 0:
                    orders.append({"side": "sell", "type": "limit", "price": self._rp(ba), "qty": int(rem)})
            else:
                px = ba - self.tick if spread > 1.5 * self.tick else ba
                orders.append({"side": "sell", "type": "limit", "price": self._rp(px), "qty": int(q)})

        # Keep inventory working around the core position with small passive quotes
        if abs(diff) <= 2:
            qb = 2 if pos + 2 <= self.max_pos else max(0, self.max_pos - pos)
            qs = 2 if pos - 2 >= -self.max_pos else max(0, pos + self.max_pos)
            if diff > 0:
                qb = 0
            elif diff < 0:
                qs = 0
            if qb > 0:
                orders.append({"side": "buy", "type": "limit", "price": self._rp(bb), "qty": int(qb)})
            if qs > 0:
                orders.append({"side": "sell", "type": "limit", "price": self._rp(ba), "qty": int(qs)})

        return orders[: self.max_orders]
