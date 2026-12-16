import math
import numpy as np


class Strategy:
    """
    The 1987 pit local: be the house.

    Every step he quotes both sides around his own idea of fair value. The
    spread he charges is "premium", priced off the slow volatility he has
    learned to expect. While realized movement stays below what he is
    charging, he collects the spread. He leans against the range: he gets
    short into rallies away from fair and long into dips, and runs that
    inventory the way a floor trader runs delta, nudged back toward a target
    and never left to drift.

    When the tape goes bad he stops quoting and flattens with market orders.
    Bad means one step that is far bigger than normal, fast volatility that
    blows out against slow volatility, or a cluster of large moves. After
    that he stays out of the pit for a while. When he comes back he trades
    smaller and works his size back up slowly. A big drawdown from peak
    equity shrinks him the same way, because one gap day can ruin the month.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.last_mid = None
        self.fair = None          # slow anchor ("where the stock lives")
        self.fair_fast = None     # faster anchor, detects drift of the range
        self.var_slow = None      # the "implied" he is charging for
        self.var_fast = None      # what the tape is actually delivering
        self.n = 0

        self.cooldown = 0         # steps left out of the pit after a burn
        self.scar = 1.0           # size multiplier after getting burned
        self.big_moves = []       # recent steps with large moves
        self.peak_equity = None
        self.flatten_mode = False

    # ---------- helpers ----------
    def _round_down(self, p):
        return math.floor(p / self.tick + 1e-9) * self.tick

    def _round_up(self, p):
        return math.ceil(p / self.tick - 1e-9) * self.tick

    def _flatten(self, pos):
        orders = []
        remaining = abs(pos)
        side = "sell" if pos > 0 else "buy"
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        return orders

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        if mid is None or not np.isfinite(mid) or mid <= 0:
            return self._flatten(pos) if self.flatten_mode and pos != 0 else []
        if bb is None or not np.isfinite(bb):
            bb = mid - self.tick
        if ba is None or not np.isfinite(ba):
            ba = mid + self.tick
        self.n += 1

        # Initialize on the first valid observation.
        if self.last_mid is None:
            self.last_mid = mid
            self.fair = mid
            self.fair_fast = mid
            init_sig = max(self.tick / mid, 1e-4)
            self.var_slow = init_sig ** 2
            self.var_fast = init_sig ** 2
            self.peak_equity = cash + pos * mid
            return []

        r = math.log(mid / self.last_mid)
        self.last_mid = mid
        sig_slow = math.sqrt(max(self.var_slow, 1e-12))

        # Gap / burn detection, using the volatility he expected before this move.
        warm = self.n > 30
        gap = warm and abs(r) > 5.0 * sig_slow
        if warm and abs(r) > 3.0 * sig_slow:
            self.big_moves.append(self.n)
        self.big_moves = [s for s in self.big_moves if self.n - s <= 15]
        cluster = len(self.big_moves) >= 3

        # Update volatility estimates.
        r2 = r * r
        self.var_fast = 0.8 * self.var_fast + 0.2 * r2
        # The slow estimate absorbs shocks only partially, so the house is slow to reprice.
        self.var_slow = 0.985 * self.var_slow + 0.015 * min(r2, 16.0 * self.var_slow)
        sig_slow = math.sqrt(max(self.var_slow, 1e-12))
        sig_fast = math.sqrt(max(self.var_fast, 1e-12))
        vol_ratio = sig_fast / sig_slow

        blowout = warm and vol_ratio > 2.6

        # Equity and drawdown.
        equity = cash + pos * mid
        if equity > self.peak_equity:
            self.peak_equity = equity
        dd = self.peak_equity - equity
        dd_limit = 0.03 * mid * self.max_pos
        bleeding = warm and dd > dd_limit

        if gap or cluster or blowout:
            # The house is on fire: stop quoting, flatten, leave the pit.
            self.cooldown = 25 if gap else 15
            self.scar = max(0.3, self.scar * 0.5)
            self.flatten_mode = True
            self.big_moves = []
            # Re-anchor fair value to the new price. The old range is gone.
            self.fair = mid
            self.fair_fast = mid
            return self._flatten(pos) if pos != 0 else []

        if bleeding:
            self.scar = max(0.3, min(self.scar, 0.5))
            self.peak_equity = equity  # take the loss, reset the month's watermark

        # Update fair value anchors.
        self.fair = 0.97 * self.fair + 0.03 * mid
        self.fair_fast = 0.85 * self.fair_fast + 0.15 * mid

        if self.cooldown > 0:
            self.cooldown -= 1
            if pos != 0:
                return self._flatten(pos)
            self.flatten_mode = False
            return []
        self.flatten_mode = False

        # The scar heals slowly.
        self.scar = min(1.0, self.scar + 0.004)

        # Size and pricing of the "premium".
        # The range anchor slides toward the fast fair when the range itself drifts.
        anchor = 0.7 * self.fair + 0.3 * self.fair_fast
        sig_px = sig_slow * mid
        range_width = max(sig_px * 6.0, 2 * self.tick)
        z = (mid - anchor) / range_width
        z = max(-1.5, min(1.5, z))

        # Sell rallies and buy dips, but taper the lean as the move stretches.
        # A trader who lets the range fight him at 3 sigma is a trader who blows up.
        if abs(z) <= 1.0:
            lean = z
        else:
            lean = math.copysign(max(0.0, 2.0 - abs(z)), z)
        cap = int(self.max_pos * self.scar * (0.8 if not warm else 1.0))
        target = -lean * 0.6 * cap

        # Order-flow toxicity from recent signed trades.
        vols = obs.get("trade_volumes") or []
        recent = vols[-12:]
        tot = sum(abs(v) for v in recent)
        flow = (sum(recent) / tot) if tot > 0 else 0.0

        # Half-spread: base premium plus a widener for vol excess.
        half = max(self.tick, 1.1 * sig_px)
        if vol_ratio > 1.3:
            half *= 1.0 + (vol_ratio - 1.3)
        mkt_half = (ba - bb) / 2.0
        half = max(half, 0.5 * mkt_half)

        # Inventory skew: move the reservation price toward the target delta.
        gap_inv = pos - target
        skew = (gap_inv / max(1.0, float(self.max_pos))) * 2.0 * half
        reservation = mid - skew + flow * 0.5 * half

        # Widen the side that faces one-sided flow: don't sell into a stampede.
        bid_half = half * (1.0 + max(0.0, -flow) * 0.8)
        ask_half = half * (1.0 + max(0.0, flow) * 0.8)

        bid_px = self._round_down(reservation - bid_half)
        ask_px = self._round_up(reservation + ask_half)
        bid_px = min(bid_px, self._round_down(ba - self.tick))
        ask_px = max(ask_px, self._round_up(bb + self.tick))
        if ask_px <= bid_px:
            ask_px = bid_px + self.tick

        orders = []
        base = max(1, int(round(self.max_qty * self.scar)))

        # Room left under the position limit, scaled by the scar.
        long_room = max(0, cap - pos)
        short_room = max(0, cap + pos)

        # Size each side by distance from target.
        buy_bias = 1.0 + max(0.0, -gap_inv) / max(1.0, cap) * 1.5
        sell_bias = 1.0 + max(0.0, gap_inv) / max(1.0, cap) * 1.5
        bq1 = min(self.max_qty, int(round(base * min(buy_bias, 1.5))), long_room)
        sq1 = min(self.max_qty, int(round(base * min(sell_bias, 1.5))), short_room)

        if bq1 > 0:
            orders.append({"side": "buy", "type": "limit",
                           "price": round(bid_px, 2), "qty": int(bq1)})
        if sq1 > 0:
            orders.append({"side": "sell", "type": "limit",
                           "price": round(ask_px, 2), "qty": int(sq1)})

        # A second, deeper layer: catches the overshoots the range pays for.
        if warm and self.scar > 0.6:
            step_out = max(self.tick, self._round_up(half))
            bq2 = min(self.max_qty, base // 2 + 1, max(0, long_room - bq1))
            sq2 = min(self.max_qty, base // 2 + 1, max(0, short_room - sq1))
            if bq2 > 0 and z < 0.8:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(bid_px - step_out, 2), "qty": int(bq2)})
            if sq2 > 0 and z > -0.8:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(ask_px + step_out, 2), "qty": int(sq2)})

        # Hard hedge: if inventory is badly over the cap, hit the market for part of it.
        if abs(pos) > cap + self.max_qty:
            excess = abs(pos) - cap
            q = min(self.max_qty, excess)
            orders.append({"side": "sell" if pos > 0 else "buy",
                           "type": "market", "qty": int(q)})

        return orders[: self.max_orders]
