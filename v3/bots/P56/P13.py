import math
import numpy as np


class Strategy:
    """
    Somebody always knows; my job is to notice they know.

    No opinion on value. A quiet price means nothing. When the price jumps hard
    and the tape agrees, an insider is at work: jump on with size, grab the
    profit fast, get out. If a hard move comes the other way, somebody bigger
    knows something else, so flip. Money in a position is treated as already lost,
    so there is no tight stop, only "the story is dead" exits.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # what counts as a "hard" move
        self.windows = (2, 5, 10)
        self.k_sigma = 2.2
        self.vol_window = 120
        self.warmup = 20

        # how long a rumour stays fresh
        self.stall_steps = 8
        self.max_hold = 30
        self.cooldown_steps = 4

        self.mids = []
        self.last_pos = 0
        self.last_cash = None
        self.avg_price = 0.0
        self.entry_step = 0
        self.entry_move = 0.0
        self.best_seen = 0.0
        self.best_step = 0
        self.cooldown_until = 0

    # ---------- bookkeeping ----------

    def _update_fills(self, pos, cash, mid, step):
        if self.last_cash is None:
            self.last_cash = cash
            self.last_pos = pos
            if pos != 0:
                self._start_trade(mid, mid, step)
            return
        dpos = pos - self.last_pos
        if dpos != 0:
            px = -(cash - self.last_cash) / dpos
            if not math.isfinite(px) or px <= 0 or abs(px - mid) > 0.2 * abs(mid):
                px = mid
            if pos == 0:
                self.avg_price = 0.0
                self.cooldown_until = step + self.cooldown_steps
            elif self.last_pos == 0 or self.last_pos * pos < 0:
                self._start_trade(px, mid, step)
            elif abs(pos) > abs(self.last_pos):
                old = abs(self.last_pos)
                add = abs(dpos)
                self.avg_price = (self.avg_price * old + px * add) / (old + add)
        self.last_pos = pos
        self.last_cash = cash

    def _start_trade(self, px, mid, step):
        self.avg_price = px
        self.entry_step = step
        self.best_seen = mid
        self.best_step = step

    # ---------- reading the market ----------

    def _noise(self):
        # ordinary noise, measured before the latest few steps so that the
        # jump itself does not hide the jump
        hist = self.mids[-(self.vol_window + 4):-3]
        if len(hist) < 8:
            return self.tick
        d = np.diff(np.array(hist, dtype=float))
        return max(float(np.sqrt(np.mean(d * d))), 0.3 * self.tick)

    def _tape(self, obs):
        vols = obs.get("trade_volumes") or []
        recent = [float(v) for v in vols[-12:]]
        total = sum(abs(v) for v in recent)
        if total <= 0:
            return 0.0
        return sum(recent) / total

    def _signal(self, spread, sigma, tape):
        """Returns (direction, strength, move size)."""
        best = (0, 0.0, 0.0)
        now = self.mids[-1]
        for w in self.windows:
            if len(self.mids) <= w:
                continue
            move = now - self.mids[-1 - w]
            need = max(self.k_sigma * sigma * math.sqrt(w),
                       1.2 * spread,
                       3.0 * self.tick)
            strength = abs(move) / need
            if strength < 1.0:
                continue
            d = 1 if move > 0 else -1
            # the tape should agree, unless the move is too violent to argue with
            if tape * d < 0.1 and strength < 1.6:
                continue
            # it must still be going, not already coming back
            if (now - self.mids[-2]) * d < -0.25 * abs(move):
                continue
            if strength > best[1]:
                best = (d, strength, abs(move))
        return best

    # ---------- orders ----------

    def _slice(self, side, price, qty):
        orders = []
        price = round(max(self.tick, round(price / self.tick) * self.tick), 2)
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_qty)
            orders.append({"side": side, "type": "limit",
                           "price": price, "qty": int(q)})
            qty -= q
        return orders

    def _grab(self, delta, bid, ask, slack):
        """Cross the spread now, paying up to slack through the touch."""
        if delta > 0:
            return self._slice("buy", ask + slack, delta)
        if delta < 0:
            return self._slice("sell", bid - slack, -delta)
        return []

    def _dump(self, pos):
        """Out, at whatever price they give."""
        side = "sell" if pos > 0 else "buy"
        left = abs(pos)
        orders = []
        while left > 0 and len(orders) < self.max_orders:
            q = min(left, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            left -= q
        return orders

    # ---------- main ----------

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0) or 0)
        cash = float(obs.get("cash", 0.0) or 0.0)
        mid = obs.get("mid")
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")

        if mid is None or bid is None or ask is None:
            return []
        mid, bid, ask = float(mid), float(bid), float(ask)
        if not (math.isfinite(mid) and math.isfinite(bid) and math.isfinite(ask)):
            return []
        if bid <= 0 or ask <= 0:
            return []

        spread = max(ask - bid, self.tick)
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-250:]

        self._update_fills(pos, cash, mid, step)

        if len(self.mids) < self.warmup:
            return []

        sigma = self._noise()
        tape = self._tape(obs)
        direction, strength, move = self._signal(spread, sigma, tape)

        if pos != 0:
            return self._manage(step, pos, mid, bid, ask, spread, sigma,
                                tape, direction, strength, move)

        if direction == 0:
            return []
        # just got out: only something really violent pulls me back in
        if step < self.cooldown_until and strength < 1.5:
            return []

        self.entry_move = move
        return self._grab(direction * self._size(strength), bid, ask,
                          self._slack(spread, move))

    def _size(self, strength):
        # 60% of the limit on any real move, everything on a violent one
        frac = min(1.0, 0.6 + 0.8 * (strength - 1.0))
        return max(1, int(round(self.max_pos * frac)))

    def _slack(self, spread, move):
        return max(2 * self.tick, 0.5 * spread, 0.2 * move)

    def _manage(self, step, pos, mid, bid, ask, spread, sigma,
                tape, direction, strength, move):
        side = 1 if pos > 0 else -1

        if (mid - self.best_seen) * side > 0:
            self.best_seen = mid
            self.best_step = step

        # hard move against me: somebody else knows better, go with them
        if direction == -side:
            self.entry_move = move
            target = direction * self._size(strength)
            return self._grab(target - pos, bid, ask, self._slack(spread, move))

        exit_px = bid if side > 0 else ask
        profit = (exit_px - self.avg_price) * side
        peak = (self.best_seen - self.avg_price) * side
        goal = max(0.6 * self.entry_move, 2.5 * sigma,
                   1.0 * spread, 3 * self.tick)

        # the money is there: take it before they do
        if profit >= goal:
            return self._dump(pos)

        # had a decent profit and it is leaking away
        if profit > 0 and peak >= 0.6 * goal and profit < 0.5 * peak:
            return self._dump(pos)

        # the whole jump has been given back: the rumour was false
        dead = max(1.2 * self.entry_move, 4.0 * sigma, 2.0 * spread)
        if (mid - self.avg_price) * side < -dead:
            return self._dump(pos)

        # nobody is pushing any more
        stalled = step - self.best_step >= self.stall_steps
        if stalled and (tape * side < 0.1 or profit > 0):
            return self._dump(pos)
        if step - self.entry_step >= self.max_hold:
            return self._dump(pos)

        # still running early on: pile in while it is fresh
        if (direction == side and abs(pos) < self.max_pos
                and step - self.entry_step <= 4):
            want = self._size(strength)
            if want > abs(pos):
                self.entry_move = max(self.entry_move, move)
                return self._grab(side * (want - abs(pos)), bid, ask,
                                  self._slack(spread, move))

        # leave the whole lot on offer at my price for whoever arrives late
        target_px = self.avg_price + side * goal
        if side > 0:
            return self._slice("sell", max(target_px, bid + self.tick), pos)
        return self._slice("buy", min(target_px, ask - self.tick), -pos)
