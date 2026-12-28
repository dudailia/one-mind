import math
import numpy as np


class Strategy:
    """
    Fibonacci pullback day trade.
    Draw the fib on the last swing, wait for the 61.8, enter with the trend,
    tight stop just behind the level. Half off at the old extreme, the rest at
    the 127.2 extension. Stopped out? Price always comes back to test the level.
    """

    FIB_WATCH = 0.382
    FIB_ENTRY = 0.618
    FIB_EXT = 0.272          # 127.2% projection beyond the old extreme
    STOP_FRAC = 0.12         # stop just behind the 61.8, before the 78.6
    LOTS = (30, 40, 50)      # more size on each re-test of the same level
    WARMUP = 20
    MAX_HOLD = 400

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.n = 0
        self.last_mid = None
        self.avg_move = 2.0 * self.tick
        self.avg_spread = 2.0 * self.tick

        # zigzag state
        self.dir = 0
        self.hi = None
        self.lo = None
        self.pivot = None    # last confirmed swing point

        self.fib = None      # the fib currently drawn on the chart
        self.trade = None    # the open trade

    # ---------- helpers ----------
    def _px(self, p):
        return round(max(self.tick, round(p / self.tick) * self.tick), 2)

    def _slice(self, side, qty, price=None):
        out = []
        qty = int(qty)
        while qty > 0 and len(out) < self.max_orders:
            q = min(qty, self.max_qty)
            order = {"side": side,
                     "type": "market" if price is None else "limit",
                     "qty": int(q)}
            if price is not None:
                order["price"] = self._px(price)
            out.append(order)
            qty -= q
        return out

    # ---------- reading the swings ----------
    def _swing_size(self):
        return max(5.0 * self.tick, 2.5 * self.avg_spread, 6.0 * self.avg_move)

    def _zigzag(self, mid):
        """Returns (side, start, end) when a swing leg is confirmed."""
        thr = self._swing_size()
        if self.hi is None:
            self.hi = self.lo = mid
            return None

        if self.dir == 0:
            self.hi = max(self.hi, mid)
            self.lo = min(self.lo, mid)
            if mid - self.lo >= thr:
                self.dir, self.pivot, self.hi = 1, self.lo, mid
            elif self.hi - mid >= thr:
                self.dir, self.pivot, self.lo = -1, self.hi, mid
            return None

        if self.dir == 1:
            self.hi = max(self.hi, mid)
            if self.hi - mid >= thr:
                leg = (1, self.pivot, self.hi)
                self.dir, self.pivot, self.lo = -1, self.hi, mid
                return leg
        else:
            self.lo = min(self.lo, mid)
            if mid - self.lo >= thr:
                leg = (-1, self.pivot, self.lo)
                self.dir, self.pivot, self.hi = 1, self.lo, mid
                return leg
        return None

    def _draw(self, side, start, end):
        self.fib = {"side": side, "start": start, "end": end,
                    "tries": 0, "armed": True}

    def _levels(self, fib):
        s = fib["side"]
        size = abs(fib["end"] - fib["start"])
        level = fib["end"] - s * self.FIB_ENTRY * size
        gap = max(3.0 * self.tick, 1.5 * self.avg_spread, self.STOP_FRAC * size)
        return level, level - s * gap, size

    def _update_fib(self, mid):
        leg = self._zigzag(mid)

        # 100% retraced: that swing is dead, erase it
        if self.fib is not None:
            f = self.fib
            if f["side"] * (mid - f["start"]) < 0:
                self.fib = None

        if leg is not None:
            side, start, end = leg
            big_enough = abs(end - start) >= 2.0 * self._swing_size()
            inside = side * (mid - start) > 0
            if big_enough and inside:
                if self.fib is None:
                    self._draw(side, start, end)
                elif self.fib["side"] == side and side * (end - self.fib["end"]) >= 0:
                    # trend made a new extreme, redraw on the fresh leg
                    self._draw(side, start, end)

        if self.fib is not None:
            f = self.fib
            s = f["side"]
            if s * (mid - f["end"]) > 0:
                # new extreme, drag the fib along
                f["end"] = mid
                f["tries"] = 0
                f["armed"] = True
            elif not f["armed"]:
                level, _, _ = self._levels(f)
                if s * (mid - level) >= self.tick:
                    f["armed"] = True

    # ---------- trade management ----------
    def _close_book(self):
        """Position is flat again: account for how the trade ended."""
        t = self.trade
        self.trade = None
        if t["exiting"] and not t["scaled"] and self.fib is not None:
            if self.fib["side"] == t["side"]:
                self.fib["tries"] += 1
                self.fib["armed"] = False

    def _manage(self, mid, pos, step):
        t = self.trade
        s = t["side"]
        size = abs(pos)
        exit_side = "sell" if s > 0 else "buy"
        entry_side = "buy" if s > 0 else "sell"

        if size < t["last_size"]:
            t["adding"] = False
        t["last_size"] = size
        t["peak"] = max(t["peak"], size)
        runner = t["peak"] // 2

        if not t["scaled"] and not t["adding"] and size <= runner:
            t["scaled"] = True
            t["stop"] = t["level"]        # runner goes to breakeven

        if s * (mid - t["stop"]) <= 0:
            t["exiting"] = True
        if step - t["step"] > self.MAX_HOLD:
            t["exiting"] = True

        if t["exiting"]:
            t["adding"] = False
            return self._slice(exit_side, size)

        # price already bounced away from the level, stop filling the entry
        if s * (mid - t["level"]) > 0.3 * abs(t["t1"] - t["level"]):
            t["adding"] = False

        orders = []
        if t["scaled"]:
            orders += self._slice(exit_side, size, t["t2"])
        elif t["adding"]:
            missing = t["lot"] - size
            if missing > 0:
                orders += self._slice(entry_side, missing, t["level"])
        else:
            orders += self._slice(exit_side, size - runner, t["t1"])
            orders += self._slice(exit_side, min(runner, size), t["t2"])
        return orders[: self.max_orders]

    def _open_trade(self, pos, step):
        s = 1 if pos > 0 else -1
        p = self.pending
        if p is None or p["side"] != s:
            return False
        self.trade = {
            "side": s, "level": p["level"], "stop": p["stop"],
            "t1": p["t1"], "t2": p["t2"], "lot": p["lot"],
            "step": step, "peak": abs(pos), "last_size": abs(pos),
            "adding": True, "scaled": False, "exiting": False,
        }
        return True

    pending = None

    def _hunt(self, mid):
        """Flat: leave the order sitting at the 61.8."""
        self.pending = None
        f = self.fib
        if f is None or not f["armed"] or f["tries"] >= len(self.LOTS):
            return []
        s = f["side"]
        level, stop, size = self._levels(f)

        pulled_back = s * (f["end"] - mid) >= self.FIB_WATCH * size
        still_valid = s * (mid - stop) > self.tick
        if not pulled_back or not still_valid:
            return []

        lot = min(self.LOTS[f["tries"]], self.max_pos)
        self.pending = {
            "side": s, "level": level, "stop": stop, "lot": lot,
            "t1": f["end"] - s * self.tick,      # just in front of the crowd
            "t2": f["end"] + s * self.FIB_EXT * size,
        }
        return self._slice("buy" if s > 0 else "sell", lot, level)

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        pos = int(obs.get("position", 0) or 0)
        step = int(obs.get("step", self.n))
        if mid is None or not math.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)

        self.n += 1
        spread = obs.get("spread")
        if spread is not None and math.isfinite(spread) and spread > 0:
            self.avg_spread += 0.05 * (float(spread) - self.avg_spread)
        if self.last_mid is not None:
            self.avg_move += 0.03 * (abs(mid - self.last_mid) - self.avg_move)
        self.last_mid = mid

        if pos == 0 and self.trade is not None:
            self._close_book()

        self._update_fib(mid)

        if pos != 0:
            if self.trade is not None and self.trade["side"] * pos < 0:
                self.trade = None
            if self.trade is None and not self._open_trade(pos, step):
                # no plan behind this position, get out
                return self._slice("sell" if pos > 0 else "buy", abs(pos))
            return self._manage(mid, pos, step)

        if self.n < self.WARMUP:
            return []
        return self._hunt(mid)
