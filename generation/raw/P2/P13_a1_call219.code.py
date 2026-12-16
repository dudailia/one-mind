import math
import numpy as np


class Strategy:
    """
    Moscow OTC, 1994. Prices mean nothing until they move hard.
    Somebody always knows; my job is to notice they know.
    When the tape jumps with size behind it, I jump in with it.
    I take the money fast, and I assume every position can go to zero.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.hist_len = 200

        # Signal settings: only a hard move counts
        self.win = 5              # look-back for the "sharp move"
        self.vol_win = 60         # baseline noise estimate
        self.k_enter = 2.8        # move must exceed this many sigmas
        self.flow_min = 0.25      # trade flow must agree, at least this much

        # Exits: grab profit fast, run when wrong
        self.tp_sig = 2.0         # take profit, in sigmas of window move
        self.sl_sig = 1.5         # stop loss
        self.trail_sig = 1.2      # give back this much from the peak, then out
        self.max_hold = 25        # steps; insiders' news is priced in by then
        self.cooldown = 5

        # Bookkeeping
        self.last_pos = 0
        self.last_cash = None
        self.entry_px = None
        self.entry_step = None
        self.peak_px = None
        self.direction = 0        # +1 long, -1 short, 0 flat
        self.target = 0
        self.cool_until = -1
        self.sig_at_entry = None

    # ---------- helpers ----------
    def _sigma(self):
        n = len(self.mids)
        if n < 15:
            return None
        arr = np.asarray(self.mids[-(self.vol_win + 1):], dtype=float)
        d = np.diff(arr)
        if d.size < 10:
            return None
        s = float(np.std(d))
        floor = self.tick * 0.5
        return max(s, floor)

    def _flow(self, vols, n=15):
        if not vols:
            return 0.0
        v = np.asarray(vols[-n:], dtype=float)
        tot = float(np.sum(np.abs(v)))
        if tot <= 0:
            return 0.0
        return float(np.sum(v)) / tot

    def _orders_to(self, pos, target):
        orders = []
        diff = int(target - pos)
        if diff == 0:
            return orders
        side = "buy" if diff > 0 else "sell"
        rem = abs(diff)
        while rem > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, rem)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            rem -= q
        return orders

    def _update_entry(self, pos, cash):
        # Estimate fill price from cash change, and keep an average entry
        if self.last_cash is None:
            self.last_cash = cash
            self.last_pos = pos
            return
        dpos = pos - self.last_pos
        dcash = cash - self.last_cash
        if dpos != 0:
            fill_px = -dcash / dpos if dpos != 0 else None
            if fill_px is not None and (not math.isfinite(fill_px) or fill_px <= 0):
                fill_px = None
            if fill_px is not None:
                prev = self.last_pos
                if prev == 0 or (prev > 0) != (pos > 0) or pos == 0:
                    # new position, or flipped through zero
                    self.entry_px = fill_px if pos != 0 else None
                elif abs(pos) > abs(prev):
                    # adding: weighted average
                    if self.entry_px is None:
                        self.entry_px = fill_px
                    else:
                        self.entry_px = (self.entry_px * abs(prev) + fill_px * abs(dpos)) / abs(pos)
                # reducing: keep the entry price
        if pos == 0:
            self.entry_px = None
        self.last_pos = pos
        self.last_cash = cash

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            step = int(obs.get("step", 0))
            mid = float(obs.get("mid", 0.0) or 0.0)
            bb = obs.get("best_bid")
            ba = obs.get("best_ask")
            pos = int(obs.get("position", 0))
            cash = float(obs.get("cash", 0.0))
            vols = list(obs.get("trade_volumes", []) or [])

            if not math.isfinite(mid) or mid <= 0:
                if bb and ba and bb > 0 and ba > 0:
                    mid = 0.5 * (float(bb) + float(ba))
                elif self.mids:
                    mid = self.mids[-1]
                else:
                    return []

            self.mids.append(mid)
            if len(self.mids) > self.hist_len:
                self.mids = self.mids[-self.hist_len:]

            self._update_entry(pos, cash)

            sigma = self._sigma()
            if sigma is None or len(self.mids) <= self.win:
                return []

            move = self.mids[-1] - self.mids[-1 - self.win]
            win_sig = sigma * math.sqrt(self.win)
            z = move / win_sig if win_sig > 0 else 0.0
            flow = self._flow(vols)

            # ---------- in a position: manage it ----------
            if pos != 0:
                d = 1 if pos > 0 else -1
                if self.direction != d:
                    # position appeared/flipped without our records: adopt it
                    self.direction = d
                    self.entry_step = step
                    self.peak_px = mid
                    self.sig_at_entry = win_sig
                if self.entry_px is None:
                    self.entry_px = mid
                if self.entry_step is None:
                    self.entry_step = step
                ref_sig = self.sig_at_entry if self.sig_at_entry else win_sig

                if self.peak_px is None:
                    self.peak_px = mid
                if d > 0:
                    self.peak_px = max(self.peak_px, mid)
                else:
                    self.peak_px = min(self.peak_px, mid)

                pnl_move = (mid - self.entry_px) * d
                giveback = (self.peak_px - mid) * d
                held = step - self.entry_step

                exit_now = False
                if pnl_move >= self.tp_sig * ref_sig:
                    exit_now = True                      # take the money and run
                elif pnl_move <= -self.sl_sig * ref_sig:
                    exit_now = True                      # it's going to zero, get out
                elif (self.peak_px - self.entry_px) * d > 0.5 * ref_sig and giveback >= self.trail_sig * ref_sig:
                    exit_now = True                      # insiders are leaving
                elif held >= self.max_hold:
                    exit_now = True                      # the secret is out
                elif z * d < -self.k_enter:
                    exit_now = True                      # hard move against me: someone knows otherwise

                if exit_now:
                    self.target = 0
                    orders = self._orders_to(pos, 0)
                    if abs(pos) <= self.max_qty * self.max_orders:
                        # whole exit goes out this step; reset when flat
                        pass
                    self.cool_until = step + self.cooldown
                    # Reversal: a hard opposite move with flow gets joined right away
                    if z * d < -self.k_enter and flow * d < -self.flow_min:
                        self.direction = 0
                        tgt = -d * self.max_pos
                        self.target = tgt
                        self.cool_until = step
                        self.entry_step = step
                        self.peak_px = mid
                        self.sig_at_entry = win_sig
                        self.direction = -d
                        return self._orders_to(pos, tgt)
                    return orders

                # Still in the trade: finish building toward target if partially filled
                if self.target != 0 and (self.target > 0) == (d > 0) and abs(pos) < abs(self.target):
                    # only keep adding if the move is still going our way
                    if z * d > 0.5 * self.k_enter:
                        return self._orders_to(pos, self.target)
                return []

            # ---------- flat: wait for someone to show their hand ----------
            self.direction = 0
            self.peak_px = None
            self.entry_step = None
            self.sig_at_entry = None

            if step < self.cool_until:
                return []

            # A sharp move with the tape agreeing. Don't ask why; join it.
            last_jump = self.mids[-1] - self.mids[-2]
            one_step_z = last_jump / sigma if sigma > 0 else 0.0

            sharp = abs(z) >= self.k_enter or abs(one_step_z) >= self.k_enter * 1.6
            if not sharp:
                return []

            d = 1 if (z if abs(z) >= self.k_enter else one_step_z) > 0 else -1
            if flow * d < self.flow_min:
                return []  # price moved but nobody is paying up: noise, not knowledge

            # Reckless: full size, at market, now.
            tgt = d * self.max_pos
            self.target = tgt
            self.direction = d
            self.entry_step = step
            self.peak_px = mid
            self.sig_at_entry = win_sig
            return self._orders_to(pos, tgt)

        except Exception:
            return []
