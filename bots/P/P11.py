import math
import numpy as np


class Strategy:
    """
    Fibonacci pullback day trader.
    Find the last swing leg. Wait for price to pull back to the 61.8% level.
    Get in at the level with a tight stop just below it and target a retest
    of the swing extreme. Price always comes back to test the level, always.
    Take lots of small stops; the winners pay for them.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = max(1, int(params.get("max_order_qty", 10)))
        self.max_orders = max(1, int(params.get("max_orders_per_tick", 10)))

        self.prices = []
        self.lookback = 80        # bars to look back for the swing
        self.min_bars = 25
        self.min_leg_bars = 4     # the leg must take some time to build
        self.max_hold = 150       # day trader: don't marry the position
        self.size = min(60, self.max_pos)  # high appetite, big clip

        self.trade = None         # active trade plan
        self.plan = None          # plan being quoted while flat
        self.cooldown_until = 0

    # ---------- helpers ----------
    def _rnd(self, p, mode="near"):
        t = self.tick
        x = p / t
        if mode == "down":
            x = math.floor(x + 1e-9)
        elif mode == "up":
            x = math.ceil(x - 1e-9)
        else:
            x = round(x)
        return round(x * t, 8)

    def _chunks(self, side, qty, otype, price=None, budget=None):
        out = []
        if budget is None:
            budget = self.max_orders
        qty = int(qty)
        while qty > 0 and len(out) < budget:
            q = min(qty, self.max_q)
            o = {"side": side, "type": otype, "qty": int(q)}
            if otype == "limit":
                o["price"] = float(price)
            out.append(o)
            qty -= q
        return out

    def _swing(self, spread):
        win = self.prices[-self.lookback:]
        n = len(win)
        arr = np.asarray(win, dtype=float)
        ihi = int(np.argmax(arr))
        ilo = int(np.argmin(arr))
        hi = float(arr[ihi])
        lo = float(arr[ilo])
        rng = hi - lo
        min_rng = max(10 * self.tick, 6 * spread)
        if rng < min_rng or abs(ihi - ilo) < self.min_leg_bars:
            return None
        return ihi, ilo, hi, lo, rng, n

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = obs.get("mid")
        if mid is None or not isinstance(mid, (int, float)) or not math.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)
        step = int(obs.get("step", 0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        if best_bid is None or not math.isfinite(best_bid):
            best_bid = mid
        if best_ask is None or not math.isfinite(best_ask):
            best_ask = mid
        spread = obs.get("spread")
        if spread is None or not math.isfinite(spread) or spread < 0:
            spread = max(best_ask - best_bid, self.tick)

        self.prices.append(mid)
        if len(self.prices) > 400:
            self.prices = self.prices[-400:]

        pos = int(obs.get("position", 0))
        orders = []

        # ===== in a position: manage it =====
        if pos != 0:
            if self.trade is None or (self.trade["side"] == "long") != (pos > 0):
                # adopt from plan, or build a fallback plan
                if self.plan is not None and (self.plan["side"] == "long") == (pos > 0):
                    self.trade = dict(self.plan)
                    self.trade["start"] = step
                else:
                    buf = max(5 * self.tick, 2 * spread)
                    if pos > 0:
                        self.trade = {"side": "long", "level": mid, "stop": mid - buf,
                                      "target": mid + 2 * buf, "start": step}
                    else:
                        self.trade = {"side": "short", "level": mid, "stop": mid + buf,
                                      "target": mid - 2 * buf, "start": step}
            self.plan = None
            tr = self.trade
            held = step - tr["start"]

            if tr["side"] == "long":
                if best_bid <= tr["stop"] or held > self.max_hold:
                    # stopped out: take the small loss, move on
                    self.cooldown_until = step + 3
                    return self._chunks("sell", pos, "market")
                tgt = self._rnd(max(tr["target"], best_bid + self.tick), "up")
                orders += self._chunks("sell", pos, "limit", tgt)
                # still at the level? fill the rest of the clip
                room = min(self.size, self.max_pos) - pos
                lvl = self._rnd(tr["level"], "down")
                if room > 0 and mid <= tr["level"] + 2 * spread and mid > tr["stop"]:
                    orders += self._chunks("buy", room, "limit", lvl,
                                           budget=self.max_orders - len(orders))
            else:
                if best_ask >= tr["stop"] or held > self.max_hold:
                    self.cooldown_until = step + 3
                    return self._chunks("buy", -pos, "market")
                tgt = self._rnd(min(tr["target"], best_ask - self.tick), "down")
                orders += self._chunks("buy", -pos, "limit", tgt)
                room = min(self.size, self.max_pos) + pos
                lvl = self._rnd(tr["level"], "up")
                if room > 0 and mid >= tr["level"] - 2 * spread and mid < tr["stop"]:
                    orders += self._chunks("sell", room, "limit", lvl,
                                           budget=self.max_orders - len(orders))
            return orders[: self.max_orders]

        # ===== flat: hunt for the 61.8 pullback =====
        self.trade = None
        self.plan = None
        if step < self.cooldown_until or len(self.prices) < self.min_bars:
            return []

        sw = self._swing(spread)
        if sw is None:
            return []
        ihi, ilo, hi, lo, rng, n = sw
        stop_buf = max(2 * self.tick, spread, 0.10 * rng)

        if ilo < ihi and (n - 1 - ihi) >= 2:
            # uptrend leg low -> high, now pulling back
            level = hi - 0.618 * rng
            stop = max(level - stop_buf, lo + self.tick)
            retr = (hi - mid) / rng
            if 0.38 <= retr <= 0.75 and mid > stop:
                px = self._rnd(level, "down")
                self.plan = {"side": "long", "level": level, "stop": stop,
                             "target": hi, "start": step}
                orders = self._chunks("buy", self.size, "limit", px)

        elif ihi < ilo and (n - 1 - ilo) >= 2:
            # downtrend leg high -> low, now bouncing back
            level = lo + 0.618 * rng
            stop = min(level + stop_buf, hi - self.tick)
            retr = (mid - lo) / rng
            if 0.38 <= retr <= 0.75 and mid < stop:
                px = self._rnd(level, "up")
                self.plan = {"side": "short", "level": level, "stop": stop,
                             "target": lo, "start": step}
                orders = self._chunks("sell", self.size, "limit", px)

        return orders[: self.max_orders]
