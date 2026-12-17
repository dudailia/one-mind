# Strategy: Liquidity-migration lead trader that goes with the direction in which resting depth across all five book levels is relocating faster than the mid price, gated by a volatility-squeeze filter, scaling its position with signal strength and holding roughly 10-50 steps with hysteresis, a volatility stop and a hard time cap.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.cogs = []
        self.hist_cap = 260

        self.lag = 18            # migration look-back
        self.s = 0.0             # smoothed migration score
        self.alpha = 2.0 / (9 + 1)

        self.direction = 0       # current regime: +1 long, -1 short, 0 flat
        self.entry_price = None
        self.hold = 0
        self.block_dir = 0
        self.block_left = 0

        self.enter_th = 0.45
        self.exit_th = 0.08
        self.max_hold = 50

    # ---------- helpers ----------
    def _cog(self, bids, asks, mid):
        num = 0.0
        den = 0.0
        for p, q in bids:
            if q > 0:
                num += p * q
                den += q
        for p, q in asks:
            if q > 0:
                num += p * q
                den += q
        if den <= 0:
            return mid
        return num / den

    def _sigma(self, n):
        m = self.mids
        if len(m) < 3:
            return self.tick
        arr = np.asarray(m[-(n + 1):], dtype=float)
        d = np.diff(arr)
        if d.size < 2:
            return self.tick
        sd = float(np.std(d))
        return max(sd, 0.25 * self.tick)

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        mid = float(obs.get("mid", 0.0))
        pos = int(obs.get("position", 0))
        best_bid = float(obs.get("best_bid", mid))
        best_ask = float(obs.get("best_ask", mid))
        if not (mid > 0) or math.isnan(mid):
            return []

        cog = self._cog(bids, asks, mid)
        self.mids.append(mid)
        self.cogs.append(cog)
        if len(self.mids) > self.hist_cap:
            self.mids = self.mids[-self.hist_cap:]
            self.cogs = self.cogs[-self.hist_cap:]

        L = self.lag
        if len(self.mids) <= L + 2:
            return []

        sig_s = self._sigma(20)
        sig_l = self._sigma(200)

        # Liquidity migration: how far the depth-weighted book centre moved
        # relative to how far the mid moved, normalised by volatility.
        d_cog = self.cogs[-1] - self.cogs[-1 - L]
        d_mid = self.mids[-1] - self.mids[-1 - L]
        norm = sig_s * math.sqrt(L) + self.tick
        raw = (d_cog - 0.5 * d_mid) / norm
        raw = max(-4.0, min(4.0, raw))
        self.s += self.alpha * (raw - self.s)
        s = self.s

        # Volatility-squeeze weighting: migration signals matter more when
        # short-term volatility is compressed relative to its longer level.
        ratio = sig_s / (sig_l + 1e-12)
        vweight = max(0.45, min(1.15, 1.6 - ratio))

        if self.block_left > 0:
            self.block_left -= 1
            if self.block_left == 0:
                self.block_dir = 0

        # ----- regime management -----
        if self.direction != 0:
            self.hold += 1
            adverse = (self.entry_price - mid) * self.direction
            stop = 3.5 * sig_s * math.sqrt(max(self.hold, 4)) + 2 * self.tick
            exit_now = False
            if self.direction * s < self.exit_th:
                exit_now = True          # signal decayed or flipped
            if adverse > stop:
                exit_now = True          # volatility stop
            if self.hold >= self.max_hold:
                exit_now = True          # time cap
            if exit_now:
                if self.hold >= self.max_hold or adverse > stop:
                    self.block_dir = self.direction
                    self.block_left = 6
                self.direction = 0
                self.entry_price = None
                self.hold = 0

        if self.direction == 0:
            if abs(s) > self.enter_th:
                d = 1 if s > 0 else -1
                if d != self.block_dir:
                    self.direction = d
                    self.entry_price = mid
                    self.hold = 0

        # ----- target position -----
        if self.direction == 0:
            target = 0
        else:
            strength = min(1.0, max(0.25, abs(s) / 1.6))
            mag = strength * vweight * self.max_pos
            # fade size slightly as the hold ages to lock in the move
            if self.hold > 30:
                mag *= max(0.5, 1.0 - (self.hold - 30) / 40.0)
            mag = int(round(mag / 5.0)) * 5
            mag = max(10, min(self.max_pos, mag))
            target = self.direction * mag

        diff = target - pos
        if abs(diff) < 3:
            return []

        # trade at most 20 shares per step toward target
        step_qty = min(abs(diff), 2 * self.max_qty)
        side = "buy" if diff > 0 else "sell"
        spread = max(best_ask - best_bid, self.tick)

        orders = []
        remaining = step_qty
        n = 0
        while remaining > 0 and n < self.max_orders:
            q = min(self.max_qty, remaining)
            if side == "buy":
                # marketable limit, slightly through the touch if the spread is tight
                px = best_ask if spread <= 3 * self.tick else best_ask - self.tick
                if self.direction == 0:
                    px = best_ask
            else:
                px = best_bid if spread <= 3 * self.tick else best_bid + self.tick
                if self.direction == 0:
                    px = best_bid
            px = round(round(px / self.tick) * self.tick, 2)
            orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
            remaining -= q
            n += 1
        return orders
