# Strategy: Phone-based leaderboard momentum chaser that ranks the current 20-step volatility-normalized gain against its own recent history, jumps aggressively into whatever is ranking as a "top gainer" (or "top loser" for shorts) while the very short-term move still points the same way, sizes up faster when the run is accelerating, and dumps the position as soon as the micro-move turns or price slips off its post-entry peak.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.scores = []
        self.peak = None
        self.trough = None
        self.last_side = 0

    def _vol(self):
        n = min(len(self.mids), 60)
        if n < 5:
            return self.tick
        arr = np.asarray(self.mids[-n:], dtype=float)
        d = np.diff(arr)
        v = float(np.std(d)) if d.size > 1 else 0.0
        return max(v, self.tick)

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid", None)
        try:
            mid = float(mid)
        except Exception:
            mid = None
        if mid is None or not math.isfinite(mid) or mid <= 0:
            tp = obs.get("trade_prices", []) or []
            if tp:
                mid = float(tp[-1])
            elif self.mids:
                mid = self.mids[-1]
            else:
                return []
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]

        pos = int(obs.get("position", 0))
        if len(self.mids) < 25:
            return []

        vol = self._vol()
        roc20 = mid - self.mids[-21]
        score = roc20 / (vol * math.sqrt(20.0))
        self.scores.append(score)
        if len(self.scores) > 300:
            self.scores = self.scores[-300:]
        if len(self.scores) < 20:
            return []

        hist = np.asarray(self.scores[:-1], dtype=float)
        rank = float(np.mean(hist < score))  # leaderboard percentile

        roc3 = mid - self.mids[-4]
        roc8 = mid - self.mids[-9]
        accel_up = (roc8 / 8.0) > max(roc20 / 20.0, 0.0)
        accel_dn = (roc8 / 8.0) < min(roc20 / 20.0, 0.0)

        # Track peak/trough since entering the current side
        side = 1 if pos > 0 else (-1 if pos < 0 else 0)
        if side != self.last_side:
            self.peak = mid
            self.trough = mid
            self.last_side = side
        if side > 0:
            self.peak = max(self.peak if self.peak is not None else mid, mid)
        elif side < 0:
            self.trough = min(self.trough if self.trough is not None else mid, mid)

        target = pos
        if rank >= 0.72 and roc3 > 0:
            frac = min(1.0, max(0.0, (rank - 0.55) / 0.40))
            if accel_up:
                frac = min(1.0, frac * 1.5 + 0.2)
            target = int(round(self.max_pos * frac))
            if pos > target and roc3 > 0:
                target = max(target, pos)  # don't trim a running winner
        elif rank <= 0.28 and roc3 < 0:
            frac = min(1.0, max(0.0, (0.45 - rank) / 0.40))
            if accel_dn:
                frac = min(1.0, frac * 1.5 + 0.2)
            target = -int(round(self.max_pos * frac))
            if pos < target and roc3 < 0:
                target = min(target, pos)
        else:
            if pos > 0:
                if roc3 <= 0 or rank < 0.6:
                    target = 0  # crowd is turning, get out
                else:
                    target = int(pos * 0.7)  # lock some in as it cools
            elif pos < 0:
                if roc3 >= 0 or rank > 0.4:
                    target = 0
                else:
                    target = int(pos * 0.7)
            else:
                target = 0

        # Trailing bail-out off the post-entry extreme
        if pos > 0 and self.peak is not None and mid < self.peak - 1.5 * vol:
            target = min(target, 0)
        if pos < 0 and self.trough is not None and mid > self.trough + 1.5 * vol:
            target = max(target, 0)

        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos
        if diff == 0:
            return []

        best_bid = obs.get("best_bid", mid)
        best_ask = obs.get("best_ask", mid)
        try:
            best_bid = float(best_bid)
            best_ask = float(best_ask)
        except Exception:
            best_bid, best_ask = mid, mid
        if not math.isfinite(best_bid) or best_bid <= 0:
            best_bid = mid
        if not math.isfinite(best_ask) or best_ask <= 0:
            best_ask = mid

        # Entering/adding: chase hard (up to 30/step). Exiting: up to 20/step.
        adding = (diff > 0 and pos >= 0) or (diff < 0 and pos <= 0)
        max_step = 3 * self.max_qty if adding else 2 * self.max_qty
        qty_total = min(abs(diff), max_step)
        n_orders = min(self.max_orders, int(math.ceil(qty_total / float(self.max_qty))))

        orders = []
        remaining = qty_total
        for _ in range(n_orders):
            q = min(self.max_qty, remaining)
            if q <= 0:
                break
            if diff > 0:
                px = round(best_ask + 2 * self.tick, 2)
                orders.append({"side": "buy", "type": "limit", "price": px, "qty": int(q)})
            else:
                px = round(max(best_bid - 2 * self.tick, self.tick), 2)
                orders.append({"side": "sell", "type": "limit", "price": px, "qty": int(q)})
            remaining -= q
        return orders
