import math
import numpy as np


class Strategy:
    """
    Watch the queue, not the chart.

    A 1999 bund screen trader, moved from the pit to point-and-click. There are no
    faces on a screen, only the queue at the touch. Each step we ask two things:
      - Is size at the best price absorbing hits and coming back (refreshing)?
        Someone is defending that level, so join their side.
      - Is the queue being pulled, or did the level break? Then step away right
        now, at market, without arguing with it.
    Moderate size, quick in and out, and a hard daily loss limit. Once it is hit
    we are done for the day.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # moderate risk: never use the full limit
        self.cap = max(1, int(round(self.max_pos * 0.6)))
        self.eps = self.tick * 0.25

        # queue memory
        self.prev_bb = None
        self.prev_ba = None
        self.prev_bsz = 0.0
        self.prev_asz = 0.0
        self.bid_score = 0.0
        self.ask_score = 0.0
        self.bid_age = 0
        self.ask_age = 0
        self.bid_peak = 0.0
        self.ask_peak = 0.0
        self.avg_top = None
        self.decay = 0.82

        # trade tape memory
        self.prev_tape = []

        # book-keeping
        self.prev_pos = 0
        self.prev_cash = None
        self.entry = None
        self.start_equity = None
        self.peak_equity = None
        self.loss_limit = None
        self.halted = False
        self.cooldown = 0
        self.hold = 0

    # ------------------------------------------------------------------ helpers
    def _new_trades(self, prices, vols):
        cur = [(round(float(p), 6), float(v)) for p, v in zip(prices, vols)]
        prev = self.prev_tape
        self.prev_tape = cur
        if not prev:
            return []
        n, m = len(cur), len(prev)
        best_k = 0
        for k in range(min(n, m), 0, -1):
            if prev[m - k:] == cur[:k]:
                best_k = k
                break
        if best_k == 0 and n > 0 and m > 0:
            # no overlap found; treat whole window as new if it changed
            return cur if cur != prev else []
        return cur[best_k:]

    def _update_entry(self, pos, cash):
        if self.prev_cash is None:
            self.prev_cash = cash
            self.prev_pos = pos
            return
        dpos = pos - self.prev_pos
        if dpos != 0:
            px = -(cash - self.prev_cash) / dpos
            if not (px > 0 and math.isfinite(px)):
                px = None
            old = self.prev_pos
            if pos == 0:
                self.entry = None
            elif px is not None:
                if old == 0 or (old > 0) != (pos > 0):
                    self.entry = px
                elif abs(pos) > abs(old):
                    if self.entry is None:
                        self.entry = px
                    else:
                        self.entry = (self.entry * abs(old) + px * abs(dpos)) / abs(pos)
                # reducing: keep entry
        self.prev_cash = cash
        self.prev_pos = pos

    def _orders(self, plan):
        out = []
        for side, typ, qty, price in plan:
            qty = int(qty)
            while qty > 0 and len(out) < self.max_orders:
                q = min(qty, self.max_q)
                o = {"side": side, "type": typ, "qty": int(q)}
                if typ == "limit":
                    o["price"] = round(float(price), 2)
                out.append(o)
                qty -= q
        return out

    def _score_side(self, same, improved, prev_sz, sz, hit, avg):
        if same:
            expected = prev_sz - hit
            refill = sz - expected
            if hit > 0 and sz >= 0.6 * prev_sz:
                # absorbed the hit and came back: the defender is here
                return min(3.0, (hit + max(refill, 0.0)) / avg)
            if refill < -0.5 * max(prev_sz, 1.0):
                # size pulled without trades: queue disappearing
                return -1.5
            if hit > 0 and sz < 0.3 * max(prev_sz, 1.0):
                return -1.0  # being eaten through
            return 0.15 * float(np.sign(refill))
        if improved:
            return 0.4
        return -2.5  # level broke

    # --------------------------------------------------------------- main loop
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        mid = float(obs.get("mid", 0.0))

        self._update_entry(pos, cash)
        new = self._new_trades(obs.get("trade_prices") or [], obs.get("trade_volumes") or [])

        if not bids or not asks or mid <= 0:
            return []

        bb, bsz = float(bids[0][0]), float(bids[0][1])
        ba, asz = float(asks[0][0]), float(asks[0][1])
        spread = max(ba - bb, self.tick)

        # ---------------- daily loss limit
        equity = cash + pos * mid
        if self.start_equity is None:
            self.start_equity = equity
            self.peak_equity = equity
            self.loss_limit = max(0.012 * mid * self.max_pos, 40 * self.tick * self.max_pos * 0.1)
        self.peak_equity = max(self.peak_equity, equity)
        if (equity - self.start_equity < -self.loss_limit or
                self.peak_equity - equity > 1.5 * self.loss_limit):
            self.halted = True
        if self.halted:
            if pos > 0:
                return self._orders([("sell", "market", pos, None)])
            if pos < 0:
                return self._orders([("buy", "market", -pos, None)])
            return []

        # ---------------- queue reading
        top = 0.5 * (bsz + asz)
        self.avg_top = top if self.avg_top is None else 0.95 * self.avg_top + 0.05 * top
        avg = max(self.avg_top, 1.0)

        if self.prev_bb is None:
            self.prev_bb, self.prev_ba = bb, ba
            self.prev_bsz, self.prev_asz = bsz, asz
            self.bid_peak, self.ask_peak = bsz, asz
            return []

        hit_b = sum(-v for p, v in new if v < 0 and p <= self.prev_bb + self.eps)
        lift_a = sum(v for p, v in new if v > 0 and p >= self.prev_ba - self.eps)

        bid_same = abs(bb - self.prev_bb) < self.eps
        ask_same = abs(ba - self.prev_ba) < self.eps
        ev_b = self._score_side(bid_same, bb > self.prev_bb, self.prev_bsz, bsz, hit_b, avg)
        ev_a = self._score_side(ask_same, ba < self.prev_ba, self.prev_asz, asz, lift_a, avg)

        bid_broke = (not bid_same) and bb < self.prev_bb
        ask_broke = (not ask_same) and ba > self.prev_ba

        self.bid_score = self.decay * self.bid_score + ev_b
        self.ask_score = self.decay * self.ask_score + ev_a
        if bid_broke:
            self.bid_score = min(self.bid_score, -1.0)
        if ask_broke:
            self.ask_score = min(self.ask_score, -1.0)

        if bid_same:
            self.bid_age += 1
            self.bid_peak = max(self.bid_peak, bsz)
        else:
            self.bid_age = 0
            self.bid_peak = bsz
        if ask_same:
            self.ask_age += 1
            self.ask_peak = max(self.ask_peak, asz)
        else:
            self.ask_age = 0
            self.ask_peak = asz

        bid_vanishing = bid_same and bsz < 0.3 * self.bid_peak and self.bid_peak > 0.5 * avg
        ask_vanishing = ask_same and asz < 0.3 * self.ask_peak and self.ask_peak > 0.5 * avg

        self.prev_bb, self.prev_ba = bb, ba
        self.prev_bsz, self.prev_asz = bsz, asz

        if self.cooldown > 0:
            self.cooldown -= 1
        self.hold = self.hold + 1 if pos != 0 else 0

        imb = (bsz - asz) / max(bsz + asz, 1.0)
        plan = []

        # ---------------- step away: the queue behind us is gone
        stop_dist = max(4 * self.tick, 2.0 * spread)
        if pos > 0:
            adverse = self.entry is not None and (bb - self.entry) < -stop_dist
            if bid_broke or bid_vanishing or self.bid_score < -0.5 or adverse:
                self.cooldown = 3 if adverse else 1
                return self._orders([("sell", "market", pos, None)])
        elif pos < 0:
            adverse = self.entry is not None and (self.entry - ba) < -stop_dist
            if ask_broke or ask_vanishing or self.ask_score < -0.5 or adverse:
                self.cooldown = 3 if adverse else 1
                return self._orders([("buy", "market", -pos, None)])

        # ---------------- which side is the defender on?
        long_ok = (self.bid_score > 1.4 and self.bid_score > self.ask_score + 1.0
                   and bsz >= 0.5 * avg and self.bid_age >= 2 and not bid_vanishing)
        short_ok = (self.ask_score > 1.4 and self.ask_score > self.bid_score + 1.0
                    and asz >= 0.5 * avg and self.ask_age >= 2 and not ask_vanishing)

        strong_long = long_ok and self.bid_score > 3.0 and imb > 0.2 and spread <= 2.5 * self.tick
        strong_short = short_ok and self.ask_score > 3.0 and imb < -0.2 and spread <= 2.5 * self.tick

        if self.cooldown == 0:
            if long_ok and pos < self.cap:
                room = self.cap - max(pos, 0)
                if strong_long:
                    plan.append(("buy", "market", min(self.max_q // 2 or 1, room), None))
                    room -= min(self.max_q // 2 or 1, room)
                if room > 0:
                    plan.append(("buy", "limit", min(self.max_q, room), bb))
            elif short_ok and pos > -self.cap:
                room = self.cap - max(-pos, 0)
                if strong_short:
                    plan.append(("sell", "market", min(self.max_q // 2 or 1, room), None))
                    room -= min(self.max_q // 2 or 1, room)
                if room > 0:
                    plan.append(("sell", "limit", min(self.max_q, room), ba))

        # ---------------- working the exit while the queue still holds
        if pos > 0:
            target = ba
            if self.entry is not None:
                target = max(ba, self.entry + 2 * self.tick)
            # if the offer is refreshing against us, just get out at the touch
            if self.ask_score > self.bid_score or self.hold > 60:
                target = ba
            plan.append(("sell", "limit", pos, target))
        elif pos < 0:
            target = bb
            if self.entry is not None:
                target = min(bb, self.entry - 2 * self.tick)
            if self.bid_score > self.ask_score or self.hold > 60:
                target = bb
            plan.append(("buy", "limit", -pos, target))

        return self._orders(plan)
