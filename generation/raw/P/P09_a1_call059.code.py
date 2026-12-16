import math
import numpy as np


class Strategy:
    """
    Co-located book-imbalance taker.
    The book leans before the price moves. When one side is thin and the other
    is heavy, hit the thin side and get out within a heartbeat.
    "If I'm holding it longer than a heartbeat, something went wrong."
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Per-trade clip: moderate size, many trades.
        self.clip = min(30, self.max_pos)

        # Signal parameters
        self.level_weights = np.array([1.0, 0.6, 0.35, 0.2, 0.1])
        self.base_threshold = 0.35
        self.threshold = self.base_threshold
        self.max_spread_ticks = 3.0

        # Holding discipline
        self.max_hold = 3            # steps; anything longer is a mistake
        self.stop_ticks = 3.0
        self.take_ticks = 2.0
        self.cooldown = 1

        # State
        self.entry_step = None
        self.entry_price = None
        self.entry_side = 0
        self.last_exit_step = -10
        self.last_trade_count = 0

        # Online calibration of the edge: did the mid move the way the book leaned?
        self.pending = []            # (step_due, mid_at_signal, direction)
        self.edge_ewma = 0.0
        self.edge_alpha = 0.05
        self.horizon = 2

    # ------------------------------------------------------------------ helpers
    def _imbalance(self, bids, asks):
        n = min(len(bids), len(asks), len(self.level_weights))
        if n == 0:
            return 0.0, 0.0
        w = self.level_weights[:n]
        bq = np.array([float(q) for _, q in bids[:n]])
        aq = np.array([float(q) for _, q in asks[:n]])
        wb = float(np.dot(w, bq))
        wa = float(np.dot(w, aq))
        tot = wb + wa
        deep = (wb - wa) / tot if tot > 0 else 0.0

        b1 = float(bids[0][1])
        a1 = float(asks[0][1])
        t1 = b1 + a1
        top = (b1 - a1) / t1 if t1 > 0 else 0.0
        return deep, top

    def _flow(self, vols):
        if not vols:
            return 0.0
        recent = vols[-10:]
        tot = sum(abs(v) for v in recent)
        if tot <= 0:
            return 0.0
        return sum(recent) / tot

    def _orders(self, side, qty):
        out = []
        qty = int(qty)
        while qty > 0 and len(out) < self.max_orders:
            q = min(qty, self.max_qty)
            out.append({"side": side, "type": "market", "qty": q})
            qty -= q
        return out

    def _flatten(self, pos):
        if pos > 0:
            return self._orders("sell", pos)
        if pos < 0:
            return self._orders("buy", -pos)
        return []

    def _update_calibration(self, step, mid):
        still = []
        for due, m0, d in self.pending:
            if step >= due:
                move = (mid - m0) / self.tick * d
                self.edge_ewma = (1 - self.edge_alpha) * self.edge_ewma + self.edge_alpha * move
            else:
                still.append((due, m0, d))
        self.pending = still[-50:]
        # If the lean stops paying, demand a heavier book; if it pays, loosen slightly.
        if self.edge_ewma < 0.0:
            self.threshold = min(0.7, self.threshold + 0.005)
        elif self.edge_ewma > 0.5:
            self.threshold = max(0.25, self.threshold - 0.002)
        else:
            self.threshold += (self.base_threshold - self.threshold) * 0.01

    # --------------------------------------------------------------- main loop
    def on_tick(self, obs: dict) -> list:
        try:
            step = int(obs.get("step", 0))
            pos = int(obs.get("position", 0))
            bids = obs.get("bids") or []
            asks = obs.get("asks") or []

            if not bids or not asks:
                # Blind book: no edge. Get flat if we're carrying anything stale.
                if pos != 0 and self.entry_step is not None and step - self.entry_step >= self.max_hold:
                    self.entry_step = None
                    self.last_exit_step = step
                    return self._flatten(pos)
                return []

            best_bid = float(bids[0][0])
            best_ask = float(asks[0][0])
            if best_ask <= best_bid:
                return []
            mid = 0.5 * (best_bid + best_ask)
            spread = best_ask - best_bid
            spread_ticks = spread / self.tick

            self._update_calibration(step, mid)

            deep, top = self._imbalance(bids, asks)
            flow = self._flow(obs.get("trade_volumes") or [])
            signal = 0.6 * deep + 0.3 * top + 0.1 * flow

            # Record every strong lean for calibration, traded or not.
            if abs(signal) > self.base_threshold:
                self.pending.append((step + self.horizon, mid, 1 if signal > 0 else -1))

            # ------------------------------------------------ manage open risk
            if pos != 0:
                side = 1 if pos > 0 else -1
                if self.entry_step is None:
                    # Position we don't recognise: treat as stale and dump it.
                    self.last_exit_step = step
                    return self._flatten(pos)

                held = step - self.entry_step
                exit_px = best_bid if side > 0 else best_ask
                pnl_ticks = (exit_px - self.entry_price) / self.tick * side

                lean_gone = signal * side < 0.0
                if (held >= self.max_hold or pnl_ticks <= -self.stop_ticks
                        or pnl_ticks >= self.take_ticks or lean_gone):
                    self.entry_step = None
                    self.entry_price = None
                    self.entry_side = 0
                    self.last_exit_step = step
                    return self._flatten(pos)

                # Lean strengthening and still under clip: add a little.
                if abs(pos) < self.clip and signal * side > self.threshold + 0.15 \
                        and spread_ticks <= self.max_spread_ticks:
                    add = min(self.clip - abs(pos), self.max_qty)
                    return self._orders("buy" if side > 0 else "sell", add)
                return []

            # --------------------------------------------------------- entry
            self.entry_step = None
            if step - self.last_exit_step <= self.cooldown:
                return []
            if spread_ticks > self.max_spread_ticks:
                return []

            # Wider spread costs more to cross: need a heavier lean.
            need = self.threshold + 0.05 * max(0.0, spread_ticks - 1.0)

            # Thin side must actually be thin at the touch.
            b1 = float(bids[0][1])
            a1 = float(asks[0][1])

            direction = 0
            if signal > need and top > 0.2 and a1 < b1:
                direction = 1
            elif signal < -need and top < -0.2 and b1 < a1:
                direction = -1
            if direction == 0:
                return []

            strength = min(1.0, (abs(signal) - need) / max(1e-6, 1.0 - need))
            qty = int(round(self.max_qty + strength * (self.clip - self.max_qty)))
            qty = max(1, min(qty, self.clip, self.max_pos))

            self.entry_step = step
            self.entry_side = direction
            self.entry_price = best_ask if direction > 0 else best_bid
            return self._orders("buy" if direction > 0 else "sell", qty)

        except Exception:
            return []
