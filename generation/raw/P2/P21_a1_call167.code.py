import math
import numpy as np


class Strategy:
    """
    1999 Atlanta arcade scalper. Watch the tape, wait for the jump,
    hit the quotes that haven't caught up yet, and hand the shares to
    the slow money that shows up a few seconds later. Never marry a position.
    "When the bid jumps, I'm already there and leaving."
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Style knobs
        self.clip = 30              # shares per hit (three slaps of 10)
        self.add_clip = 20          # extra size if the move keeps running
        self.max_trade_pos = 60     # never let one idea get bigger than this
        self.hold_max = 8           # steps before I bail no matter what
        self.target_ticks = 2       # where the late buyers pay me
        self.stop_mult = 2.5        # stop in units of jump threshold
        self.cooldown = 2           # breathe between round trips
        self.jump_k = 2.2           # jump = this many sigmas of a step move

        self.mids = []
        self.last_pos = 0
        self.last_cash = None
        self.entry_px = None
        self.entry_step = None
        self.trade_dir = 0
        self.added = False
        self.last_exit_step = -1000
        self.pending_entry_step = None

    # ---------- helpers ----------
    def _ok(self, x):
        try:
            return x is not None and math.isfinite(float(x))
        except Exception:
            return False

    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _split(self, side, qty, typ="market", price=None, room=None):
        orders = []
        qty = int(max(0, qty))
        if room is not None:
            qty = min(qty, int(max(0, room)))
        while qty > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, qty)
            o = {"side": side, "type": typ, "qty": int(q)}
            if typ == "limit":
                o["price"] = float(price)
            orders.append(o)
            qty -= q
        return orders

    def _update_fills(self, step, pos, cash):
        if self.last_cash is None:
            self.last_cash = cash
            self.last_pos = pos
            return
        dq = pos - self.last_pos
        if dq != 0:
            fill_px = (self.last_cash - cash) / dq
            if not self._ok(fill_px) or fill_px <= 0:
                fill_px = self.mids[-1] if self.mids else None
            if pos == 0:
                self.entry_px = None
                self.entry_step = None
                self.trade_dir = 0
                self.added = False
                self.last_exit_step = step
            elif self.last_pos == 0 or (self.last_pos > 0) != (pos > 0):
                self.entry_px = fill_px
                self.entry_step = step
                self.trade_dir = 1 if pos > 0 else -1
                self.added = False
            elif abs(pos) > abs(self.last_pos) and self.entry_px is not None and fill_px is not None:
                old = abs(self.last_pos)
                new = abs(dq)
                self.entry_px = (self.entry_px * old + fill_px * new) / (old + new)
            # reductions keep the original cost basis
        self.last_cash = cash
        self.last_pos = pos

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        step = int(obs.get("step", 0))
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))

        if not self._ok(mid):
            if self._ok(bb) and self._ok(ba):
                mid = 0.5 * (float(bb) + float(ba))
            else:
                return []
        mid = float(mid)
        bb = float(bb) if self._ok(bb) else mid - self.tick
        ba = float(ba) if self._ok(ba) else mid + self.tick
        spread = ba - bb if ba > bb else self.tick

        self.mids.append(mid)
        if len(self.mids) > 300:
            self.mids = self.mids[-300:]

        self._update_fills(step, pos, cash)

        if len(self.mids) < 12:
            return []

        # Volatility of a single-step move
        arr = np.asarray(self.mids[-60:], dtype=float)
        d = np.diff(arr)
        sd = float(np.std(d)) if d.size > 2 else self.tick
        if not math.isfinite(sd) or sd <= 0:
            sd = self.tick
        thresh = max(2.0 * self.tick, self.jump_k * sd)

        jump1 = self.mids[-1] - self.mids[-2]
        jump2 = self.mids[-1] - self.mids[-3]
        jump = jump1 if abs(jump1) >= abs(jump2) * 0.6 else jump2

        # Tape: who's been hitting whom lately
        tv = obs.get("trade_volumes") or []
        tp = obs.get("trade_prices") or []
        recent = tv[-8:] if len(tv) else []
        flow = float(sum(recent)) if recent else 0.0
        last_trade = float(tp[-1]) if len(tp) and self._ok(tp[-1]) else mid

        # Book imbalance at the touch: thin side = the stale side
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = float(sum(q for _, q in bids[:2])) if bids else 0.0
        aq = float(sum(q for _, q in asks[:2])) if asks else 0.0
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        orders = []

        # ---------------- managing a live position ----------------
        if pos != 0:
            direction = 1 if pos > 0 else -1
            if self.entry_px is None:
                self.entry_px = mid
            if self.entry_step is None:
                self.entry_step = step
            age = step - self.entry_step
            pnl = (mid - self.entry_px) * direction
            stop = max(3 * self.tick, self.stop_mult * thresh)
            against = jump * direction < -thresh

            # Out now: too old, stopped, or the tape turned on me
            if age >= self.hold_max or pnl <= -stop or against:
                side = "sell" if direction > 0 else "buy"
                return self._split(side, abs(pos), "market")

            # Move keeps running in my favor: press once
            if (not self.added and age <= 3 and jump * direction > thresh
                    and abs(pos) < self.max_trade_pos and spread <= 3 * thresh):
                room = min(self.max_pos, self.max_trade_pos) - abs(pos)
                add = min(self.add_clip, room)
                if add > 0:
                    if direction > 0:
                        orders += self._split("buy", add, "limit", self._rt(ba + self.tick))
                    else:
                        orders += self._split("sell", add, "limit", self._rt(bb - self.tick))
                    self.added = True

            # Offer it to the late crowd
            tgt = self.target_ticks * self.tick
            if age >= self.hold_max // 2:
                tgt = self.tick  # getting impatient
            n_left = self.max_orders - len(orders)
            if n_left > 0:
                if direction > 0:
                    px = max(self.entry_px + tgt, bb + self.tick)
                    if pnl > 2 * tgt:
                        px = bb  # it already paid, take the bid
                    px = self._rt(px)
                    exit_orders = self._split("sell", abs(pos), "limit", px)
                else:
                    px = min(self.entry_px - tgt, ba - self.tick)
                    if pnl > 2 * tgt:
                        px = ba
                    px = self._rt(px)
                    exit_orders = self._split("buy", abs(pos), "limit", px)
                orders += exit_orders[:n_left]
            return orders

        # ---------------- flat: hunting for the jump ----------------
        if step - self.last_exit_step < self.cooldown:
            return []
        if abs(jump) < thresh:
            return []
        # Don't pay a wide spread to chase; stale quotes are the edge, not the toll
        if spread > max(3 * self.tick, 1.5 * thresh):
            return []

        direction = 1 if jump > 0 else -1
        # Tape and book should agree the move is real
        confirm = 0
        if flow * direction > 0:
            confirm += 1
        if (last_trade - mid) * direction >= 0:
            confirm += 1
        if imb * direction > -0.3:
            confirm += 1
        if confirm < 2:
            return []

        size = min(self.clip, self.max_pos)
        if direction > 0:
            # Lift the lagging offers, cap slippage at one tick through
            px = self._rt(ba + self.tick)
            orders = self._split("buy", size, "limit", px, room=self.max_pos - pos)
        else:
            px = self._rt(bb - self.tick)
            orders = self._split("sell", size, "limit", px, room=self.max_pos + pos)
        return orders
