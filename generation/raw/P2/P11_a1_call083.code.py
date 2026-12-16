import math
import numpy as np


class Strategy:
    """
    Self-taught mini-index day trader, Fibonacci pullback style.
    "Price always comes back to test the level, always."

    Find the last clear swing. In an uptrend (swing low then swing high),
    wait for price to pull back to the 61.8% retracement and buy there,
    with a tight stop just below. Take profit on the retest of the swing
    high. Mirror the logic for shorts in a downtrend. Expect many small
    stop-outs; that is part of the game.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.hist = []
        self.count = 0
        self.max_hist = 600

        self.lookback = 80
        self.fib = 0.618
        self.zone_start = 0.5          # start watching once price is past the 50% retrace
        self.stop_frac = 0.12          # stop this fraction of the swing beyond 61.8
        self.target_frac = 0.05        # take profit just shy of the swing extreme
        self.trade_size = min(60, self.max_pos)
        self.max_hold = 150
        self.pending_life = 40
        self.cooldown = 5

        self.plan = None
        self.used = set()
        self.cooldown_until = 0

    # ---------- helpers ----------
    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _rdown(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, 2)

    def _rup(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, 2)

    def _chunks(self, side, qty, otype, price, budget):
        out = []
        qty = int(qty)
        while qty > 0 and len(out) < budget:
            q = min(qty, self.max_q)
            o = {"side": side, "type": otype, "qty": int(q)}
            if otype == "limit":
                o["price"] = float(price)
            out.append(o)
            qty -= q
        return out

    def _sigma(self):
        h = self.hist[-101:]
        if len(h) < 10:
            return self.tick
        d = np.diff(np.asarray(h, dtype=float))
        s = float(np.std(d))
        if not math.isfinite(s) or s <= 0:
            s = self.tick
        return max(s, self.tick * 0.25)

    def _find_swing(self):
        L = min(self.lookback, len(self.hist))
        w = np.asarray(self.hist[-L:], dtype=float)
        imax = int(np.argmax(w))
        imin = int(np.argmin(w))
        hi = float(w[imax])
        lo = float(w[imin])
        rng = hi - lo
        base = self.count - L
        return L, imax, imin, hi, lo, rng, base

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = obs.get("mid")
        if mid is None or not math.isfinite(mid) or mid <= 0:
            return []
        step = int(obs.get("step", self.count))
        best_bid = obs.get("best_bid", mid)
        best_ask = obs.get("best_ask", mid)
        if best_bid is None or not math.isfinite(best_bid):
            best_bid = mid
        if best_ask is None or not math.isfinite(best_ask):
            best_ask = mid
        pos = int(obs.get("position", 0))

        self.hist.append(float(mid))
        self.count += 1
        if len(self.hist) > self.max_hist:
            self.hist = self.hist[-self.max_hist:]

        if len(self.hist) < 30:
            return []

        orders = []
        budget = self.max_orders

        # ----- position with no matching plan: get out -----
        if pos != 0 and (self.plan is None or self.plan["dir"] * pos < 0):
            side = "sell" if pos > 0 else "buy"
            self.plan = None
            return self._chunks(side, abs(pos), "market", None, budget)

        # ----- manage an open trade -----
        if pos != 0:
            p = self.plan
            d = p["dir"]
            p["filled"] = True
            p["held"] += 1
            exit_side = "sell" if d > 0 else "buy"

            stopped = (d > 0 and (mid <= p["stop"] or best_bid <= p["stop"])) or \
                      (d < 0 and (mid >= p["stop"] or best_ask >= p["stop"]))
            if stopped or p["exiting"] or p["held"] > self.max_hold:
                # stopped out, take it and move on
                p["exiting"] = True
                self.used.add(p["key"])
                self.cooldown_until = step + self.cooldown
                return self._chunks(exit_side, abs(pos), "market", None, budget)

            # resting take-profit at the retest of the swing extreme
            tp = self._chunks(exit_side, abs(pos), "limit", p["target"], budget)
            orders.extend(tp)
            budget -= len(tp)

            # keep adding at the level while price sits on it
            if abs(pos) < self.trade_size and budget > 0:
                need = self.trade_size - abs(pos)
                if d > 0 and best_ask > p["stop"] and mid <= p["zone"]:
                    orders.extend(self._chunks("buy", min(need, self.max_q), "limit", p["entry"], 1))
                elif d < 0 and best_bid < p["stop"] and mid >= p["zone"]:
                    orders.extend(self._chunks("sell", min(need, self.max_q), "limit", p["entry"], 1))
            return orders

        # ----- flat -----
        if self.plan is not None:
            p = self.plan
            if p["filled"]:
                # flat after having a position: target hit or stop completed
                self.used.add(p["key"])
                if p["exiting"]:
                    self.cooldown_until = step + self.cooldown
                self.plan = None
            else:
                p["age"] += 1
                d = p["dir"]
                invalid = p["age"] > self.pending_life
                if d > 0:
                    invalid = invalid or mid >= p["target"] or mid <= p["stop"]
                else:
                    invalid = invalid or mid <= p["target"] or mid >= p["stop"]
                # the swing itself must still be the same one
                L, imax, imin, hi, lo, rng, base = self._find_swing()
                key = ("L", base + imax, base + imin) if d > 0 else ("S", base + imin, base + imax)
                if key != p["key"]:
                    invalid = True
                if invalid:
                    if mid <= p["stop"] if d > 0 else mid >= p["stop"]:
                        self.used.add(p["key"])
                    self.plan = None
                else:
                    side = "buy" if d > 0 else "sell"
                    q = min(self.max_q, self.trade_size)
                    return self._chunks(side, q, "limit", p["entry"], 1)

        if self.plan is not None or step < self.cooldown_until:
            return []

        # ----- look for a fresh setup -----
        L, imax, imin, hi, lo, rng, base = self._find_swing()
        sigma = self._sigma()
        min_rng = max(8 * self.tick, 1.8 * sigma * math.sqrt(L))
        if rng < min_rng:
            return []

        plan = None
        if imin < imax and imax <= L - 4 and imax - imin >= 5:
            # uptrend: low then high, look for the pullback to 61.8
            key = ("L", base + imax, base + imin)
            if key not in self.used:
                level = hi - self.fib * rng
                zone = hi - self.zone_start * rng
                stop = level - max(2 * self.tick, self.stop_frac * rng)
                target = hi - self.target_frac * rng
                entry = self._rdown(level + 0.5 * self.tick)
                target = self._rdown(target)
                stop = self._rdown(stop)
                if target - entry >= 3 * self.tick and mid <= zone and mid > stop + self.tick:
                    plan = {"dir": 1, "key": key, "entry": entry, "zone": zone,
                            "stop": stop, "target": target}
        elif imax < imin and imin <= L - 4 and imin - imax >= 5:
            # downtrend: high then low, short the bounce to 61.8
            key = ("S", base + imin, base + imax)
            if key not in self.used:
                level = lo + self.fib * rng
                zone = lo + self.zone_start * rng
                stop = level + max(2 * self.tick, self.stop_frac * rng)
                target = lo + self.target_frac * rng
                entry = self._rup(level - 0.5 * self.tick)
                target = self._rup(target)
                stop = self._rup(stop)
                if entry - target >= 3 * self.tick and mid >= zone and mid < stop - self.tick:
                    plan = {"dir": -1, "key": key, "entry": entry, "zone": zone,
                            "stop": stop, "target": target}

        if plan is None:
            return []

        plan.update({"filled": False, "exiting": False, "held": 0, "age": 0})
        self.plan = plan
        side = "buy" if plan["dir"] > 0 else "sell"
        q = min(self.max_q, self.trade_size)
        # resting order right on the 61.8 level: price always comes back to test it
        return self._chunks(side, q, "limit", plan["entry"], 1)
