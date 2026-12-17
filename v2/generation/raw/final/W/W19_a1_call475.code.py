# Strategy: Volatility-squeeze range trader that fades the mid's position inside its 60-step Donchian channel while short-horizon realized volatility is compressed relative to its long-run level, and switches to riding fresh channel breakouts for a limited, decaying lifetime when volatility expands.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.cap = 600
        self.chan_w = 60
        self.rv_short = 20
        self.rv_long = 300
        self.brk_dir = 0
        self.brk_age = 0
        self.brk_life = 30
        self.last_pos = None
        self.idle = 0
        self.last_mid = None

    def _clip(self, x, lo, hi):
        return lo if x < lo else (hi if x > hi else x)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        mid = obs.get("mid", None)
        bb = obs.get("best_bid", None)
        ba = obs.get("best_ask", None)
        if mid is None or not isinstance(mid, (int, float)) or not math.isfinite(mid) or mid <= 0:
            if bb and ba and bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        self.last_mid = mid
        pos = int(obs.get("position", 0))

        if self.last_pos is None or pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        self.mids.append(float(mid))
        if len(self.mids) > self.cap:
            self.mids = self.mids[-self.cap:]
        n = len(self.mids)
        if n < 5:
            return []

        arr = np.asarray(self.mids)
        W = min(self.chan_w, n)
        window = arr[-W:]
        prev = arr[-W:-1] if W > 1 else window
        hi = float(window.max())
        lo = float(window.min())
        rng = hi - lo
        p = (mid - lo) / rng - 0.5 if rng > self.tick else 0.0

        rets = np.diff(np.log(arr))
        rs = rets[-self.rv_short:]
        rl = rets[-self.rv_long:]
        sd_s = float(np.std(rs)) if len(rs) > 2 else 0.0
        sd_l = float(np.std(rl)) if len(rl) > 2 else 0.0
        c = sd_s / sd_l if sd_l > 1e-12 else 1.0

        # breakout detection: new channel extreme on expanding volatility
        prev_hi = float(prev.max()) if len(prev) else hi
        prev_lo = float(prev.min()) if len(prev) else lo
        if n >= 40 and c > 1.25:
            if mid > prev_hi and p > 0.4 and self.brk_dir <= 0:
                self.brk_dir, self.brk_age = 1, 0
            elif mid < prev_lo and p < -0.4 and self.brk_dir >= 0:
                self.brk_dir, self.brk_age = -1, 0

        if self.brk_dir != 0:
            self.brk_age += 1
            failed = (self.brk_dir > 0 and p < -0.1) or (self.brk_dir < 0 and p > 0.1)
            if self.brk_age > self.brk_life or failed:
                self.brk_dir, self.brk_age = 0, 0

        if self.brk_dir != 0:
            tgt = self.brk_dir * 75.0 * (1.0 - self.brk_age / float(self.brk_life + 5))
        else:
            w = self._clip((1.35 - c) / 0.6, 0.0, 1.0)
            w = max(w, 0.25)  # always keep a mild range-fade bias
            tgt = -p * 180.0 * w

        tgt = self._clip(tgt, -self.max_pos, self.max_pos)
        tgt_i = int(round(tgt))
        diff = tgt_i - pos

        orders = []
        if bb is None or ba is None or not (bb > 0 and ba > 0) or ba <= bb:
            bb = mid - self.tick
            ba = mid + self.tick

        if abs(diff) >= 4 or (diff != 0 and self.idle >= 3):
            remaining = abs(diff)
            side = "buy" if diff > 0 else "sell"
            k = 0
            while remaining > 0 and k < 2 and k < self.max_orders:
                q = min(remaining, self.max_qty)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                remaining -= q
                k += 1
        elif diff != 0:
            side = "buy" if diff > 0 else "sell"
            price = bb if diff > 0 else ba
            orders.append({"side": side, "type": "limit",
                           "price": round(price, 2),
                           "qty": int(min(abs(diff), self.max_qty))})
        elif self.idle >= 3:
            # nudge toward the fractional target / range-fade direction to stay active
            frac = tgt - pos
            d = 1 if frac > 0 else (-1 if frac < 0 else (-1 if p > 0 else 1))
            if abs(pos + d) <= self.max_pos:
                orders.append({"side": "buy" if d > 0 else "sell", "type": "market", "qty": 1})

        return orders
