# Strategy: Fibonacci pullback day-trader that buys 61.8% retracements in uptrends (sells them in downtrends) when an unusually large print confirms the level is holding, with tight stops, swing-extreme targets, and exits within 1-10 steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.cap = min(30, self.max_pos)
        self.last_pos = 0
        self.last_change = 0
        self.entry_step = None
        self.entry_px = None
        self.stop = None
        self.target = None
        self.dir = 0
        self.pend_stop = None
        self.pend_target = None

    def _mkt(self, side, qty):
        orders = []
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": q})
            qty -= q
        return orders

    def _flatten(self, pos):
        if pos > 0:
            return self._mkt("sell", pos)
        if pos < 0:
            return self._mkt("buy", -pos)
        return []

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        prices = np.asarray(obs.get("trade_prices", []) or [], dtype=float)
        vols = np.asarray(obs.get("trade_volumes", []) or [], dtype=float)
        mid = obs.get("mid", None)
        if mid is None or not np.isfinite(mid):
            if len(prices) == 0:
                return []
            mid = float(prices[-1])
        mid = float(mid)
        t = self.tick

        # --- position bookkeeping ---
        if pos != self.last_pos:
            self.last_change = step
            new_side = int(np.sign(pos))
            old_side = int(np.sign(self.last_pos))
            if pos == 0:
                self.entry_step = None
                self.entry_px = None
                self.stop = None
                self.target = None
                self.dir = 0
            elif new_side != old_side:
                self.entry_step = step
                self.entry_px = mid
                self.dir = new_side
                self.stop = self.pend_stop if self.pend_stop is not None else mid - new_side * 4 * t
                self.target = self.pend_target if self.pend_target is not None else mid + new_side * 6 * t
            self.last_pos = pos
        idle = step - self.last_change

        # --- warm-up: just follow the last print to stay active ---
        if len(prices) < 10 or len(vols) < 10:
            if pos == 0 and len(vols) > 0 and vols[-1] != 0:
                d = 1 if vols[-1] > 0 else -1
                self.pend_stop = mid - d * 4 * t
                self.pend_target = mid + d * 6 * t
                return self._mkt("buy" if d > 0 else "sell", 3)
            if pos != 0 and idle >= 2:
                return self._flatten(pos)
            return []

        # --- trade-size analysis: small vs unusually large prints ---
        absv = np.abs(vols)
        med = float(np.median(absv))
        thr = max(2.0 * med, float(np.percentile(absv, 80)), 1.0)
        recent = vols[-3:]
        big = recent[np.abs(recent) >= thr]
        big_flow = float(np.sum(big)) if len(big) else 0.0
        big_sig = int(np.sign(big_flow))
        small = vols[-8:][np.abs(vols[-8:]) < thr]
        small_sig = int(np.sign(np.sum(small))) if len(small) else 0

        # --- swing and Fibonacci levels ---
        win = prices[-40:]
        hi_i = int(np.argmax(win))
        lo_i = int(np.argmin(win))
        hi = float(win[hi_i])
        lo = float(win[lo_i])
        rng = hi - lo
        has_swing = rng >= 3 * t
        up = lo_i < hi_i
        trend = 1 if up else -1
        if has_swing:
            if up:
                retr = (hi - mid) / rng
                lvl618 = hi - 0.618 * rng
            else:
                retr = (mid - lo) / rng
                lvl618 = lo + 0.618 * rng
        else:
            retr = 0.0
            lvl618 = mid

        # --- manage open position ---
        if pos != 0:
            d = int(np.sign(pos))
            age = step - (self.entry_step if self.entry_step is not None else step)
            stop = self.stop if self.stop is not None else mid - d * 4 * t
            target = self.target if self.target is not None else mid + d * 6 * t
            # stop out: level broke
            if (d > 0 and mid <= stop) or (d < 0 and mid >= stop):
                return self._flatten(pos)
            # target: back at the swing extreme
            if (d > 0 and mid >= target) or (d < 0 and mid <= target):
                return self._flatten(pos)
            # time stop
            if age >= 10:
                return self._flatten(pos)
            # big print against us: the level is not holding
            if big_sig == -d:
                return self._flatten(pos)
            # keep active: add on confirming big print, otherwise trim
            if idle >= 2:
                if big_sig == d and abs(pos) + 5 <= self.cap and age < 6:
                    return self._mkt("buy" if d > 0 else "sell", 5)
                cut = max(3, abs(pos) // 2)
                cut = min(cut, abs(pos))
                return self._mkt("sell" if d > 0 else "buy", cut)
            return []

        # --- flat: look for the 61.8 pullback with large-print confirmation ---
        in_zone = has_swing and 0.45 <= retr <= 0.85
        if in_zone and big_sig == trend:
            d = trend
            buf = max(0.12 * rng, 3 * t)
            if d > 0:
                stop = min(lvl618, mid) - buf
                target = max(hi, mid + 3 * t)
            else:
                stop = max(lvl618, mid) + buf
                target = min(lo, mid - 3 * t)
            self.pend_stop = stop
            self.pend_target = target
            return self._mkt("buy" if d > 0 else "sell", 10)

        # fallback: never sit idle - "price always comes back to test the level"
        if idle >= 2 or step - self.last_change >= 2:
            if big_sig != 0:
                d = big_sig
            elif has_swing and retr > 0.3:
                d = trend
            elif small_sig != 0:
                d = small_sig
            else:
                d = trend
            span = rng if has_swing else 5 * t
            self.pend_stop = mid - d * max(4 * t, 0.15 * span)
            self.pend_target = mid + d * max(6 * t, 0.3 * span)
            return self._mkt("buy" if d > 0 else "sell", 5)

        return []
