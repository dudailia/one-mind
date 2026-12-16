import math
import numpy as np


class Strategy:
    """
    Stairs up, elevator down; I wait for the elevator.

    The strategy sits flat while the stock climbs quietly or sits pinned in a band.
    During that time it builds a "fragility" score: a steady, low-volatility climb,
    or a price held artificially tight. It does not trade on that score alone.
    It acts only when the last landing of the staircase gives way: price falls
    through the recent floor, realised volatility jumps against the calm regime,
    and sellers take over the tape and the book. Then it shorts hard and presses
    on fresh lows. It stays short until the elevator stops: a trailing stop
    measured in calm-regime volatility units, a reclaim of the broken floor, or
    signs of selling exhaustion.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.hist_cap = 700

        # regime / trade state
        self.in_trade = False
        self.entry_px = 0.0
        self.entry_step = 0
        self.trough = 0.0
        self.broken_floor = 0.0
        self.unit = 0.0            # calm-regime move unit frozen at entry
        self.target = 0
        self.pressed = 0
        self.partial_taken = False
        self.cooldown_until = -1

        # parameters
        self.calm_len = 200        # length of the staircase window
        self.gap = 8               # the break itself is excluded from the calm window
        self.min_hist = self.calm_len + self.gap + 5
        self.max_hold = 450
        self.cooldown = 60

    # ---------------------------------------------------------------- helpers
    def _valid(self, x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    def _chunks(self, side, qty, otype="market", price=None):
        orders = []
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_qty)
            o = {"side": side, "type": otype, "qty": int(q)}
            if otype == "limit":
                o["price"] = round(price, 2)
            orders.append(o)
            qty -= q
        return orders

    def _flow(self, obs, n=50):
        vols = obs.get("trade_volumes") or []
        if not vols:
            return 0.0
        v = np.asarray(vols[-n:], dtype=float)
        tot = np.sum(np.abs(v))
        if tot <= 0:
            return 0.0
        # recent prints weigh more: the elevator is about now
        w = np.linspace(0.5, 1.5, len(v))
        return float(np.sum(v * w) / (np.sum(np.abs(v) * w) + 1e-12))

    def _book_tilt(self, obs):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = sum(float(q) for _, q in bids[:5]) if bids else 0.0
        aq = sum(float(q) for _, q in asks[:5]) if asks else 0.0
        if bq + aq <= 0:
            return 0.0
        return (bq - aq) / (bq + aq)   # negative = ask-heavy

    # ---------------------------------------------------------------- main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        mid = obs.get("mid")
        if not self._valid(mid):
            tp = obs.get("trade_prices") or []
            mid = tp[-1] if tp and self._valid(tp[-1]) else (self.mids[-1] if self.mids else None)
        if not self._valid(mid):
            return []
        mid = float(mid)

        self.mids.append(mid)
        if len(self.mids) > self.hist_cap:
            self.mids = self.mids[-self.hist_cap:]

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")

        # This trader never runs a long. Clear any stray long immediately.
        if pos > 0:
            self.in_trade = False
            return self._chunks("sell", pos)

        if len(self.mids) < self.min_hist:
            if pos < 0:
                return self._chunks("buy", -pos)
            return []

        arr = np.asarray(self.mids, dtype=float)

        # -------- the staircase: calm window ending just before "now"
        seg = arr[-(self.calm_len + self.gap):-self.gap]
        sd = np.diff(seg)
        seg_vol = float(np.std(sd)) + 1e-9
        seg_vol = max(seg_vol, self.tick * 0.25)
        L = len(sd)

        rise = float(seg[-1] - seg[0])
        drift_t = rise / (seg_vol * math.sqrt(L))           # trend t-stat
        up_frac = float(np.mean(sd > 0))
        path = float(np.sum(np.abs(sd))) + 1e-12
        efficiency = abs(rise) / path                       # orderly vs noisy

        # stair fragility: steady, orderly climb with more up-steps than down
        stair = max(0.0, drift_t) * (0.5 + efficiency) * (0.5 + max(0.0, up_frac - 0.45) * 4.0)

        # peg fragility: price held in a band far tighter than its own noise implies
        band = float(np.max(seg) - np.min(seg))
        expected_band = seg_vol * math.sqrt(L) * 2.5
        peg = max(0.0, 1.0 - band / (expected_band + 1e-12)) * 2.0

        fragility = min(3.0, stair + peg)

        # the last landing of the stairs
        floor = float(np.min(seg[-60:]))

        # -------- the break: what is happening right now
        recent = arr[-30:]
        rd = np.diff(arr[-21:])
        short_vol = float(np.std(rd)) + 1e-12
        vol_ratio = short_vol / seg_vol
        drop = (float(np.max(recent)) - mid) / (seg_vol * math.sqrt(30))
        down_bias = float(np.mean(rd < 0))
        flow = self._flow(obs)
        tilt = self._book_tilt(obs)

        unit_now = seg_vol * math.sqrt(20)

        # ====================================================== in a short
        if self.in_trade or pos < 0:
            if not self.in_trade:
                # stray short with no state: adopt it
                self.in_trade = True
                self.entry_px = mid
                self.entry_step = step
                self.trough = mid
                self.broken_floor = floor
                self.unit = unit_now
                self.target = pos
                self.partial_taken = False

            self.trough = min(self.trough, mid)
            u = max(self.unit, 3 * self.tick)
            gained = (self.entry_px - self.trough) / u
            bounce = (mid - self.trough) / u
            held = step - self.entry_step

            exit_all = False
            # failed break: price reclaims the floor it fell through
            if mid > self.broken_floor + 0.5 * u and held > 3:
                exit_all = True
            # hard stop before the move pays
            if gained < 1.0 and mid > self.entry_px + 1.3 * u:
                exit_all = True
            # trailing stop that loosens as the fall gets longer
            trail = 1.6 + 0.25 * min(gained, 6.0)
            if gained >= 1.0 and bounce > trail:
                exit_all = True
            if held > self.max_hold:
                exit_all = True

            if exit_all:
                self.in_trade = False
                self.cooldown_until = step + self.cooldown
                return self._chunks("buy", -pos) if pos < 0 else []

            # elevator slowing: buyers on the tape, vol calming, a bounce under way
            if (not self.partial_taken and gained > 2.5 and flow > 0.3
                    and bounce > 0.7 and vol_ratio < 1.2):
                self.partial_taken = True
                self.target = int(math.ceil(self.target * 0.5))

            # press: a fresh low with sellers still in control adds size
            if (mid <= self.trough + 1e-9 and flow < -0.1 and tilt < 0.15
                    and gained > 0.8 * (self.pressed + 1) and self.pressed < 3
                    and not self.partial_taken):
                self.pressed += 1
                self.target = max(-self.max_pos, self.target - int(0.2 * self.max_pos))

            desired = self.target
            if desired < pos:
                # add to the short: sell into the fall
                return self._chunks("sell", pos - desired)
            if desired > pos:
                # trim: work a bid instead of paying the offer
                px = best_bid if self._valid(best_bid) else mid - self.tick
                return self._chunks("buy", desired - pos, "limit", float(px))
            return []

        # ====================================================== flat, waiting
        if step < self.cooldown_until:
            return []

        # a long climb must actually have happened (or a peg); no fragility, no trade
        if fragility < 0.8:
            return []

        broke_floor = mid < floor - 0.25 * seg_vol * math.sqrt(10)
        vol_snap = vol_ratio > 1.35
        sellers = flow < -0.15
        book_heavy = tilt < 0.2
        falling = drop > 1.3 and down_bias >= 0.5

        if not (broke_floor and vol_snap and sellers and book_heavy and falling):
            return []

        # conviction: how fragile the climb was, and how violent the snap is
        snap = (min(vol_ratio, 4.0) - 1.35) / 2.0 + (min(drop, 5.0) - 1.3) / 3.0 + (-flow - 0.15)
        conv = 0.35 + 0.15 * fragility + 0.3 * max(0.0, snap)
        conv = max(0.35, min(0.8, conv))           # remaining room is held back for pressing
        size = int(round(conv * self.max_pos))
        size = max(self.max_qty, min(self.max_pos, size))

        self.in_trade = True
        self.entry_px = mid
        self.entry_step = step
        self.trough = mid
        self.broken_floor = floor
        self.unit = unit_now
        self.target = -size
        self.pressed = 0
        self.partial_taken = False

        return self._chunks("sell", size)
