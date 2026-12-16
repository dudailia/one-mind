import math
import numpy as np


class Strategy:
    """
    Fibonacci pullback day trader, in the style of a self-taught retail trader of
    mini index futures.

    The routine:
      - Find the last clear swing (perna) on the chart: the highest high and the
        lowest low in the lookback, and which one came last.
      - Draw the Fibonacci retracement from the start of the leg to its end.
      - Wait for the pullback. Leave a resting order at the 61.8% level, or buy or
        sell the bounce off the 50%-61.8% zone once the tape confirms it.
      - Stop goes just past 78.6%. If 78.6% breaks, the leg is dead and is not traded.
      - Target 1 is a retest of the swing extreme, where half the position comes off.
        Target 2 is the 161.8% projection.
      - After target 1, the stop moves to breakeven and then trails.
      - One trade per leg. After three stops in a row, trading stops for the day.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # chart settings
        self.lookback = 150           # bars used to find the swing
        self.min_leg_ticks = 20       # a leg has to be worth drawing
        self.min_leg_bars = 12        # the leg needs some duration
        self.min_pullback_bars = 4    # the extreme has to be a few bars old
        self.hist_max = 800

        # fibonacci levels
        self.f_zone_top = 0.5
        self.f_entry = 0.618
        self.f_invalid = 0.786
        self.f_ext = 0.618            # extension beyond the extreme (161.8%)

        # sizing and risk
        self.trade_size = max(1, min(30, self.max_pos))  # number of contracts
        self.stop_pad_ticks = 2
        self.entry_window = 15        # bars to complete the entry after the first fill
        self.max_hold = 400           # time stop
        self.max_consec_losses = 3    # stop diario
        self.cooldown_len = 1500      # "come back tomorrow"

        # state
        self.prices = []
        self.g0 = 0                   # global index of prices[0]
        self.t = -1
        self.used_legs = set()
        self.pending = None           # setup that is currently being worked
        self.side = 0
        self.trade = None
        self.consec_losses = 0
        self.halt_until = -1

    # ------------------------------------------------------------------ helpers
    def _rnd(self, p, up):
        x = p / self.tick
        n = math.ceil(x - 1e-9) if up else math.floor(x + 1e-9)
        return round(n * self.tick, 8)

    def _chunks(self, orders, side, qty, typ="market", price=None):
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_q)
            o = {"side": side, "type": typ, "qty": int(q)}
            if typ == "limit":
                o["price"] = float(price)
            orders.append(o)
            qty -= q
        return orders

    def _flow(self, obs, n=10):
        v = obs.get("trade_volumes") or []
        if not v:
            return 0.0
        return float(sum(v[-n:]))

    # ------------------------------------------------------------------ main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        self.t += 1
        mid = obs.get("mid")
        if mid is None or not math.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)

        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        if bid is None or not math.isfinite(bid) or bid <= 0:
            bid = mid - self.tick
        if ask is None or not math.isfinite(ask) or ask <= 0:
            ask = mid + self.tick
        bid, ask = float(bid), float(ask)

        self.prices.append(mid)
        if len(self.prices) > self.hist_max:
            cut = len(self.prices) - self.hist_max
            self.prices = self.prices[cut:]
            self.g0 += cut

        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        equity = cash + pos * mid
        orders = []

        # ---------------- manage an open position
        if pos != 0:
            sgn = 1 if pos > 0 else -1
            if self.side != sgn or self.trade is None:
                self._open_trade(sgn, mid, equity, abs(pos))
            tr = self.trade
            tr["max_seen"] = max(tr["max_seen"], abs(pos))
            return self._manage(obs, pos, mid, bid, ask, orders)

        # ---------------- flat
        if self.side != 0 and self.trade is not None:
            self._close_trade(equity)

        if self.t < self.halt_until:
            return []
        if len(self.prices) < 60:
            return []

        return self._look_for_setup(obs, mid, bid, ask, orders)

    # ------------------------------------------------------------------ trade lifecycle
    def _open_trade(self, sgn, mid, equity, qty):
        p = self.pending
        if p is not None and p["side"] == sgn:
            stop, t1, t2, lvl, leg = p["stop"], p["t1"], p["t2"], p["entry"], p["leg"]
        else:
            d = 25 * self.tick
            stop = mid - sgn * d
            t1 = mid + sgn * d * 1.5
            t2 = mid + sgn * d * 3.0
            lvl, leg = mid, None
        self.side = sgn
        self.trade = {
            "entry": mid,
            "entry_lvl": lvl,
            "stop": stop,
            "t1": t1,
            "t2": t2,
            "leg": leg,
            "start": self.t,
            "eq0": equity,
            "t1_done": False,
            "max_seen": qty,
            "best": mid,
        }
        if leg is not None:
            self.used_legs.add(leg)
        self.pending = None

    def _close_trade(self, equity):
        tr = self.trade
        pnl = equity - tr["eq0"]
        if pnl < 0:
            self.consec_losses += 1
        else:
            self.consec_losses = 0
        if self.consec_losses >= self.max_consec_losses:
            self.halt_until = self.t + self.cooldown_len
            self.consec_losses = 0
        self.side = 0
        self.trade = None
        self.pending = None

    def _manage(self, obs, pos, mid, bid, ask, orders):
        tr = self.trade
        sgn = self.side
        qty = abs(pos)
        exit_side = "sell" if sgn > 0 else "buy"
        entry_side = "buy" if sgn > 0 else "sell"

        # track the best price reached in the trade
        if sgn > 0:
            tr["best"] = max(tr["best"], mid)
        else:
            tr["best"] = min(tr["best"], mid)

        # target 1 is done if price reached it or part of the position was taken off
        if not tr["t1_done"]:
            hit = (bid >= tr["t1"]) if sgn > 0 else (ask <= tr["t1"])
            if hit or qty < tr["max_seen"]:
                tr["t1_done"] = True

        # once target 1 is in: stop to breakeven, then trail behind the move
        if tr["t1_done"]:
            be = tr["entry"] + sgn * self.tick
            run = tr["best"] - tr["entry"]
            trail = tr["best"] - 0.5 * run
            if sgn > 0:
                tr["stop"] = max(tr["stop"], be, trail)
            else:
                tr["stop"] = min(tr["stop"], be, trail)

        # stop loss, executed at market
        stopped = (bid <= tr["stop"]) if sgn > 0 else (ask >= tr["stop"])
        timed_out = (self.t - tr["start"]) > self.max_hold
        if stopped or timed_out:
            return self._chunks(orders, exit_side, qty, "market")

        # target 2 is reached: take everything off
        t2_hit = (bid >= tr["t2"]) if sgn > 0 else (ask <= tr["t2"])
        if t2_hit:
            return self._chunks(orders, exit_side, qty, "market")

        # resting profit-taking orders
        if not tr["t1_done"]:
            half = max(1, tr["max_seen"] // 2)
            half = min(half, qty)
            p1 = self._rnd(tr["t1"], up=(sgn > 0))
            self._chunks(orders, exit_side, half, "limit", p1)
            rest = qty - half
            if rest > 0:
                p2 = self._rnd(tr["t2"], up=(sgn > 0))
                self._chunks(orders, exit_side, rest, "limit", p2)
        else:
            p2 = self._rnd(tr["t2"], up=(sgn > 0))
            self._chunks(orders, exit_side, qty, "limit", p2)

        # finish building the position at the fib level if the first fill was partial
        if (not tr["t1_done"]
                and (self.t - tr["start"]) <= self.entry_window
                and qty < self.trade_size):
            need = min(self.trade_size - qty, self.max_pos - qty)
            if need > 0:
                if sgn > 0:
                    px = self._rnd(min(tr["entry_lvl"], bid), up=False)
                else:
                    px = self._rnd(max(tr["entry_lvl"], ask), up=True)
                self._chunks(orders, entry_side, need, "limit", px)

        return orders

    # ------------------------------------------------------------------ setup
    def _look_for_setup(self, obs, mid, bid, ask, orders):
        self.pending = None
        n = min(self.lookback, len(self.prices))
        w = np.asarray(self.prices[-n:], dtype=float)
        ihi = int(np.argmax(w))
        ilo = int(np.argmin(w))
        hi = float(w[ihi])
        lo = float(w[ilo])
        rng = hi - lo
        if rng <= 0:
            return orders

        # the leg has to stand out from noise
        d = np.diff(w)
        sig = float(np.std(d)) if len(d) > 1 else 0.0
        min_rng = max(self.min_leg_ticks * self.tick, 2.5 * sig * math.sqrt(n))
        if rng < min_rng:
            return orders
        if abs(ihi - ilo) < self.min_leg_bars:
            return orders

        base = self.g0 + len(self.prices) - n
        leg = (base + ilo, base + ihi)
        if leg in self.used_legs:
            return orders

        last = n - 1
        flow = self._flow(obs)
        recent = self.prices[-6:]

        if ihi > ilo:
            # up leg: buy the pullback
            if last - ihi < self.min_pullback_bars:
                return orders
            lvl = lambda r: hi - r * rng
            zone_top = lvl(self.f_zone_top)
            entry = lvl(self.f_entry)
            invalid = lvl(self.f_invalid)
            if mid < invalid:
                self.used_legs.add(leg)     # 78.6% broke, the leg is dead
                return orders
            stop = invalid - self.stop_pad_ticks * self.tick
            t1 = hi
            t2 = hi + self.f_ext * rng
            setup = {"side": 1, "entry": entry, "stop": stop,
                     "t1": t1, "t2": t2, "leg": leg}

            if mid <= zone_top:
                bounce = (mid >= min(recent) + 2 * self.tick
                          and mid > self.prices[-2] and flow > 0)
                if bounce:
                    self.pending = setup
                    setup["entry"] = ask
                    px = self._rnd(ask, up=True)
                    return self._chunks(orders, "buy", self.trade_size, "limit", px)
            if mid <= lvl(0.382) and entry < bid:
                # resting order at the 61.8% level
                self.pending = setup
                px = self._rnd(entry, up=False)
                return self._chunks(orders, "buy", self.trade_size, "limit", px)
        else:
            # down leg: sell the pullback
            if last - ilo < self.min_pullback_bars:
                return orders
            lvl = lambda r: lo + r * rng
            zone_bot = lvl(self.f_zone_top)
            entry = lvl(self.f_entry)
            invalid = lvl(self.f_invalid)
            if mid > invalid:
                self.used_legs.add(leg)
                return orders
            stop = invalid + self.stop_pad_ticks * self.tick
            t1 = lo
            t2 = lo - self.f_ext * rng
            setup = {"side": -1, "entry": entry, "stop": stop,
                     "t1": t1, "t2": t2, "leg": leg}

            if mid >= zone_bot:
                rejection = (mid <= max(recent) - 2 * self.tick
                             and mid < self.prices[-2] and flow < 0)
                if rejection:
                    self.pending = setup
                    setup["entry"] = bid
                    px = self._rnd(bid, up=False)
                    return self._chunks(orders, "sell", self.trade_size, "limit", px)
            if mid >= lvl(0.382) and entry > ask:
                self.pending = setup
                px = self._rnd(entry, up=True)
                return self._chunks(orders, "sell", self.trade_size, "limit", px)

        return orders
