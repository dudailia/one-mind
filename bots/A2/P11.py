import math
import numpy as np


class Strategy:
    """
    Fibonacci pullback day trader.

    The tape is read as a zigzag of swings. After an impulse leg prints a
    higher high, a resting bid goes in at the 61.8% retracement with a tight
    stop just below it. The mirror trade sells a lower low that rallies back
    to 61.8%. If price runs through the stop, the trader still believes the
    level gets tested, so they take one more swing deeper at 78.6% with a
    stop under 88.6%.

    Targets: half comes off at the prior swing extreme (the retest), the rest
    rides toward the 127.2% extension with a breakeven/trailing stop.
    Expect many small losers and a few runners.

    "Price always comes back to test the level, always."
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.dec = max(0, int(round(-math.log10(self.tick)))) + 1

        self.mids = []
        # zigzag state
        self.zdir = 0
        self.ext = None
        self.hi = None
        self.lo = None
        self.pivots = []  # list of (price, 'H' or 'L')

        # fill accounting
        self.prev_pos = 0
        self.prev_cash = None
        self.avg = 0.0

        # trade state
        self.trade = None
        self.pending = None
        self.cooldown = 0

        self.base_size = min(30, self.max_pos)
        self.reentry_size = min(20, self.max_pos)
        self.max_hold = 220

    # ------------------------------------------------------------ helpers
    def _rt(self, x):
        return round(round(x / self.tick) * self.tick, self.dec)

    def _chunks(self, side, otype, qty, price=None):
        out = []
        qty = int(qty)
        while qty > 0:
            q = min(self.max_q, qty)
            o = {"side": side, "type": otype, "qty": q}
            if otype == "limit":
                o["price"] = self._rt(price)
            out.append(o)
            qty -= q
        return out

    def _threshold(self, spread):
        n = len(self.mids)
        base = 8 * self.tick
        if n < 30:
            return max(base, 10 * self.tick, 2.0 * spread)
        arr = np.asarray(self.mids[-200:], dtype=float)
        d = np.diff(arr)
        sig = float(np.std(d)) if d.size > 1 else 0.0
        if not math.isfinite(sig):
            sig = 0.0
        return max(base, 2.0 * spread, 2.5 * sig * math.sqrt(15.0))

    def _zigzag(self, p, thr):
        if self.zdir == 0:
            if self.hi is None:
                self.hi = p
                self.lo = p
                return
            self.hi = max(self.hi, p)
            self.lo = min(self.lo, p)
            if p - self.lo >= thr:
                self.pivots.append((self.lo, "L"))
                self.zdir = 1
                self.ext = p
            elif self.hi - p >= thr:
                self.pivots.append((self.hi, "H"))
                self.zdir = -1
                self.ext = p
            return
        if self.zdir == 1:
            if p > self.ext:
                self.ext = p
            elif self.ext - p >= thr:
                self.pivots.append((self.ext, "H"))
                self.zdir = -1
                self.ext = p
        else:
            if p < self.ext:
                self.ext = p
            elif p - self.ext >= thr:
                self.pivots.append((self.ext, "L"))
                self.zdir = 1
                self.ext = p
        if len(self.pivots) > 12:
            self.pivots = self.pivots[-12:]

    def _setup(self, thr):
        """Find the active Fibonacci pullback setup, if any."""
        pv = self.pivots
        if len(pv) < 2 or self.ext is None:
            return None
        min_leg = 2.2 * thr
        t = self.tick

        if self.zdir == -1 and pv[-1][1] == "H" and pv[-2][1] == "L":
            # falling from a confirmed high: buy the dip in an up leg
            H = pv[-1][0]
            L = pv[-2][0]
            leg = H - L
            if leg < min_leg:
                return None
            if len(pv) >= 3 and pv[-3][1] == "H" and H <= pv[-3][0]:
                return None  # no higher high, no uptrend
            low_since = self.ext
            f618 = H - 0.618 * leg
            stop1 = f618 - max(2 * t, 0.05 * leg)
            f786 = H - 0.786 * leg
            stop2 = H - 0.886 * leg - max(2 * t, 0.03 * leg)
            if low_since > stop1:
                lvl, stop, size, tag = f618, stop1, self.base_size, 1
            elif low_since > stop2:
                lvl, stop, size, tag = f786, stop2, self.reentry_size, 2
            else:
                return None
            return {
                "side": 1, "lvl": self._rt(lvl), "stop": stop, "size": size,
                "tp1": H - t, "tp2": H + 0.272 * leg, "leg": leg,
                "key": (round(L, 4), round(H, 4), tag),
            }

        if self.zdir == 1 and pv[-1][1] == "L" and pv[-2][1] == "H":
            # rallying from a confirmed low: sell the bounce in a down leg
            L = pv[-1][0]
            H = pv[-2][0]
            leg = H - L
            if leg < min_leg:
                return None
            if len(pv) >= 3 and pv[-3][1] == "L" and L >= pv[-3][0]:
                return None  # no lower low, no downtrend
            high_since = self.ext
            f618 = L + 0.618 * leg
            stop1 = f618 + max(2 * t, 0.05 * leg)
            f786 = L + 0.786 * leg
            stop2 = L + 0.886 * leg + max(2 * t, 0.03 * leg)
            if high_since < stop1:
                lvl, stop, size, tag = f618, stop1, self.base_size, 1
            elif high_since < stop2:
                lvl, stop, size, tag = f786, stop2, self.reentry_size, 2
            else:
                return None
            return {
                "side": -1, "lvl": self._rt(lvl), "stop": stop, "size": size,
                "tp1": L + t, "tp2": L - 0.272 * leg, "leg": leg,
                "key": (round(L, 4), round(H, 4), tag),
            }
        return None

    def _entry_orders(self, s, have, best_bid, best_ask):
        """Ladder of resting limits around the fib level."""
        room = max(0, min(s["size"], self.max_pos) - have)
        if room <= 0:
            return []
        out = []
        t = self.tick
        if s["side"] == 1:
            if best_bid <= s["stop"] + t:
                return []
            k = 0
            while room > 0 and k < 4:
                px = s["lvl"] - k * t
                if px <= s["stop"]:
                    break
                q = min(self.max_q, room)
                out.append({"side": "buy", "type": "limit", "price": self._rt(px), "qty": q})
                room -= q
                k += 1
        else:
            if best_ask >= s["stop"] - t:
                return []
            k = 0
            while room > 0 and k < 4:
                px = s["lvl"] + k * t
                if px >= s["stop"]:
                    break
                q = min(self.max_q, room)
                out.append({"side": "sell", "type": "limit", "price": self._rt(px), "qty": q})
                room -= q
                k += 1
        return out

    # ------------------------------------------------------------ main
    def on_tick(self, obs: dict) -> list:
        try:
            orders = self._run(obs)
            return orders[: self.max_orders]
        except Exception:
            return []

    def _run(self, obs):
        p = float(obs.get("mid", 0.0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        if not math.isfinite(p) or p <= 0:
            return []
        best_bid = float(best_bid) if best_bid is not None and math.isfinite(float(best_bid)) else p - self.tick
        best_ask = float(best_ask) if best_ask is not None and math.isfinite(float(best_ask)) else p + self.tick
        spread = max(self.tick, best_ask - best_bid)

        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))

        # fill accounting
        if self.prev_cash is not None and pos != self.prev_pos:
            dq = pos - self.prev_pos
            px = -(cash - self.prev_cash) / dq
            if not math.isfinite(px) or px <= 0:
                px = p
            pp = self.prev_pos
            if pp == 0 or (pp > 0) != (pos > 0) and pos != 0:
                self.avg = px
            elif abs(pos) > abs(pp):
                self.avg = (self.avg * abs(pp) + px * abs(dq)) / abs(pos)
            if pp == 0 and pos != 0 and self.trade is None and self.pending is not None:
                if (pos > 0) == (self.pending["side"] == 1):
                    tr = dict(self.pending)
                    tr["hold"] = 0
                    tr["tp1_done"] = False
                    tr["peak"] = abs(pos)
                    self.trade = tr
        self.prev_pos = pos
        self.prev_cash = cash

        self.mids.append(p)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]

        thr = self._threshold(spread)
        self._zigzag(p, thr)

        orders = []

        if pos == 0:
            if self.trade is not None:
                self.trade = None
                self.cooldown = 3
            if self.cooldown > 0:
                self.cooldown -= 1
                self.pending = None
                return []
            s = self._setup(thr)
            self.pending = s
            if s is None:
                return []
            return self._entry_orders(s, 0, best_bid, best_ask)

        # orphan position (no plan): get flat
        tr = self.trade
        if tr is None or (pos > 0) != (tr["side"] == 1):
            self.trade = None
            side = "sell" if pos > 0 else "buy"
            return self._chunks(side, "market", abs(pos))

        apos = abs(pos)
        tr["hold"] += 1
        if apos > tr["peak"]:
            tr["peak"] = apos
        t = self.tick

        if tr["side"] == 1:
            # stop check
            if best_bid <= tr["stop"]:
                self.cooldown = 4
                return self._chunks("sell", "market", apos)
            if p >= tr["tp1"] or apos < tr["peak"]:
                tr["tp1_done"] = True
            if tr["tp1_done"]:
                tr["stop"] = max(tr["stop"], self.avg + t, best_bid - max(thr, 0.35 * tr["leg"]))
            if tr["hold"] > self.max_hold and p <= self.avg + t:
                return self._chunks("sell", "market", apos)
            if not tr["tp1_done"]:
                q1 = int(math.ceil(apos / 2.0))
                orders += self._chunks("sell", "limit", q1, max(tr["tp1"], best_bid + t))
                if apos - q1 > 0:
                    orders += self._chunks("sell", "limit", apos - q1, max(tr["tp2"], best_bid + t))
                orders += self._entry_orders(tr, apos, best_bid, best_ask)
            else:
                orders += self._chunks("sell", "limit", apos, max(tr["tp2"], best_bid + t))
        else:
            if best_ask >= tr["stop"]:
                self.cooldown = 4
                return self._chunks("buy", "market", apos)
            if p <= tr["tp1"] or apos < tr["peak"]:
                tr["tp1_done"] = True
            if tr["tp1_done"]:
                tr["stop"] = min(tr["stop"], self.avg - t, best_ask + max(thr, 0.35 * tr["leg"]))
            if tr["hold"] > self.max_hold and p >= self.avg - t:
                return self._chunks("buy", "market", apos)
            if not tr["tp1_done"]:
                q1 = int(math.ceil(apos / 2.0))
                orders += self._chunks("buy", "limit", q1, min(tr["tp1"], best_ask - t))
                if apos - q1 > 0:
                    orders += self._chunks("buy", "limit", apos - q1, min(tr["tp2"], best_ask - t))
                orders += self._entry_orders(tr, apos, best_bid, best_ask)
            else:
                orders += self._chunks("buy", "limit", apos, min(tr["tp2"], best_ask - t))

        return orders
