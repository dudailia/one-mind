import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with adaptive width and a stress mode.

    Prices are handled internally in units of ticks.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.soft_pos = int(0.6 * self.max_pos)
        self.warmup = 10
        self.trend_window = 10
        self.markout_horizon = 5

        self.mids = []
        self.var_fast = 1.0
        self.var_slow = 1.0
        self.n = 0

        self.last_pos = 0
        self.pending = []          # fills awaiting markout: (step, side, qty, ref_mid)
        self.tox_prior = 0.4
        self.tox = self.tox_prior  # estimated adverse move after a fill, in ticks

        self.stress_dir = 0
        self.stress_left = 0

    # ---------- helpers ----------

    def _valid(self, x):
        return x is not None and math.isfinite(x) and x > 0

    def _limit(self, side, price_ticks, qty):
        return {
            "side": side,
            "type": "limit",
            "price": round(price_ticks * self.tick, 6),
            "qty": int(qty),
        }

    def _imbalance(self, bids, asks):
        weights = (1.0, 0.5, 0.25)
        b = sum(w * float(l[1]) for w, l in zip(weights, bids))
        a = sum(w * float(l[1]) for w, l in zip(weights, asks))
        return (b - a) / (a + b) if a + b > 0 else 0.0

    def _flow(self, volumes):
        recent = [float(v) for v in volumes[-20:]]
        total = sum(abs(v) for v in recent)
        return sum(recent) / total if total > 0 else 0.0

    def _update_vol(self, mid):
        if self.mids:
            d2 = (mid - self.mids[-1]) ** 2
            self.var_fast += 0.10 * (d2 - self.var_fast)
            # Cap the shock so a single jump does not mask a developing trend
            capped = min(d2, 16.0 * self.var_slow + 1.0)
            rate = max(0.01, 1.0 / (self.n + 2.0))
            self.var_slow += rate * (capped - self.var_slow)

    def _update_toxicity(self, mid, pos):
        change = pos - self.last_pos
        if change != 0 and self.mids:
            side = 1 if change > 0 else -1
            self.pending.append((self.n, side, abs(change), self.mids[-1]))
        self.last_pos = pos

        self.tox += 0.002 * (self.tox_prior - self.tox)
        keep = []
        for item in self.pending:
            start, side, qty, ref = item
            if self.n - start >= self.markout_horizon:
                adverse = max(-10.0, min(10.0, -side * (mid - ref)))
                weight = 0.04 * min(1.0, qty / float(self.max_qty))
                self.tox += weight * (adverse - self.tox)
            else:
                keep.append(item)
        self.pending = keep
        self.tox = max(0.0, min(6.0, self.tox))

    def _update_stress(self, mid):
        if self.stress_left > 0:
            self.stress_left -= 1
            if self.stress_left == 0:
                self.stress_dir = 0
        if len(self.mids) >= self.trend_window:
            move = mid - self.mids[-self.trend_window]
            scale = math.sqrt(max(self.var_slow, 0.05) * self.trend_window)
            if abs(move) > max(5.0, 3.5 * scale):
                self.stress_dir = 1 if move > 0 else -1
                self.stress_left = 8

    # ---------- main ----------

    def on_tick(self, obs: dict) -> list[dict]:
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        pos = int(obs.get("position", 0))

        if not self._valid(best_bid) or not self._valid(best_ask):
            return []
        bb = int(round(best_bid / self.tick))
        ba = int(round(best_ask / self.tick))
        if ba <= bb:
            return []

        mid = 0.5 * (bb + ba)
        spread = ba - bb

        self._update_vol(mid)
        self._update_toxicity(mid, pos)
        self._update_stress(mid)
        self.mids.append(mid)
        if len(self.mids) > 100:
            self.mids = self.mids[-60:]
        self.n += 1

        if self.n < self.warmup:
            return []

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        imb = self._imbalance(bids, asks)
        flow = self._flow(obs.get("trade_volumes") or [])
        sigma = math.sqrt(max(self.var_fast, 0.0))
        sigma_c = min(sigma, 5.0)

        orders = []
        effective_pos = pos

        # Stress mode: cut inventory that is on the wrong side of a fast move,
        # using price-bounded marketable limits rather than market orders.
        stressed = self.stress_dir != 0
        if stressed and pos * self.stress_dir < 0:
            remaining = min(abs(pos), 3 * self.max_qty)
            while remaining > 0 and len(orders) < self.max_orders:
                q = min(self.max_qty, remaining)
                if pos > 0:
                    orders.append(self._limit("sell", max(1, bb - 2), q))
                else:
                    orders.append(self._limit("buy", ba + 2, q))
                remaining -= q
            return orders

        # Heavy inventory with the signals against it: trim one clip.
        signal = 0.6 * imb + 0.4 * flow
        if abs(pos) >= 0.7 * self.max_pos and signal * pos < 0 and abs(signal) > 0.3:
            q = min(self.max_qty, abs(pos))
            if pos > 0:
                orders.append(self._limit("sell", bb, q))
                effective_pos -= q
            else:
                orders.append(self._limit("buy", ba, q))
                effective_pos += q
            return orders

        # Short-horizon fair value and inventory-adjusted reservation price
        fair = mid + 0.35 * min(spread, 6) * imb + 0.25 * sigma_c * flow
        inv = effective_pos / float(self.max_pos)
        reservation = fair - inv * (1.5 + 1.5 * sigma_c + 0.25 * min(spread, 10))

        half = max(0.5, 0.3 + 0.2 * sigma_c + self.tox)
        if stressed:
            half += 1.0 + sigma_c

        # Improve the touch by at most one tick and never cross the book
        bid_px = min(int(math.floor(reservation - half)), bb + 1, ba - 1)
        ask_px = max(int(math.ceil(reservation + half)), ba - 1, bb + 1)

        # Capacity: soft limit when adding, plus the full position when reducing
        buy_room = max(0, self.soft_pos - effective_pos)
        sell_room = max(0, self.soft_pos + effective_pos)

        # Do not add exposure against a fast move
        if self.stress_dir < 0:
            buy_room = max(0, -effective_pos)
        elif self.stress_dir > 0:
            sell_room = max(0, effective_pos)

        step = max(1, int(round(sigma_c)))
        for level in range(2):
            q = min(self.max_qty, buy_room)
            px = bid_px - level * step
            if q > 0 and px > 0 and len(orders) < self.max_orders:
                orders.append(self._limit("buy", px, q))
                buy_room -= q

            q = min(self.max_qty, sell_room)
            px = ask_px + level * step
            if q > 0 and len(orders) < self.max_orders:
                orders.append(self._limit("sell", px, q))
                sell_room -= q

        return orders
