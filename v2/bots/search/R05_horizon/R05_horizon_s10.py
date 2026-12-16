# Strategy: Short-horizon order-flow scalper that combines book imbalance, microprice tilt, recent signed trade flow and a fast mean-reversion term into a target position, enters with marketable limits, and exits within about 1-10 steps via time stops, stop-losses, profit-taking and signal flips.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # state
        self.ema_fast = None
        self.ema_slow = None
        self.vol = None
        self.prev_mid = None
        self.last_pos = 0
        self.last_change_step = 0
        self.entry_step = 0
        self.entry_price = 0.0
        self.block_side = 0
        self.block_until = -1

        # parameters (step-scale)
        self.max_hold = 9
        self.unit = 10
        self.orders_cap = 3  # at most ~30 shares per step to limit impact

    # ------------------------------------------------------------------
    def _num(self, x, default=0.0):
        try:
            v = float(x)
            if math.isnan(v) or math.isinf(v):
                return default
            return v
        except Exception:
            return default

    def _round_tick(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    # ------------------------------------------------------------------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        bid = self._num(obs.get("best_bid"), 0.0)
        ask = self._num(obs.get("best_ask"), 0.0)
        mid = self._num(obs.get("mid"), 0.0)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        if bid <= 0 or ask <= 0 or ask < bid:
            if mid <= 0:
                self.last_pos = pos
                return []
            bid = mid - self.tick
            ask = mid + self.tick
        if mid <= 0:
            mid = 0.5 * (bid + ask)
        spread = max(ask - bid, self.tick)

        # ---------------- position bookkeeping ----------------
        if pos != self.last_pos:
            self.last_change_step = step
            if pos != 0 and (self.last_pos == 0 or np.sign(pos) != np.sign(self.last_pos)):
                self.entry_step = step
                self.entry_price = mid
            elif pos != 0 and abs(pos) > abs(self.last_pos):
                # added to position: blend entry price, keep entry step
                w_old = abs(self.last_pos)
                w_new = abs(pos) - abs(self.last_pos)
                self.entry_price = (self.entry_price * w_old + mid * w_new) / max(w_old + w_new, 1)
        self.last_pos = pos

        # ---------------- fast statistics ----------------
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
            self.vol = max(spread, self.tick)
            self.prev_mid = mid
        dm = abs(mid - self.prev_mid)
        self.prev_mid = mid
        self.ema_fast += 0.4 * (mid - self.ema_fast)
        self.ema_slow += 0.12 * (mid - self.ema_slow)
        self.vol += 0.1 * (max(dm, 0.5 * self.tick) - self.vol)
        vol = max(self.vol, self.tick)

        # ---------------- signals ----------------
        # 1) depth imbalance (top 3 levels, weighted toward touch)
        bq = 0.0
        aq = 0.0
        wts = (1.0, 0.6, 0.3)
        for i in range(min(3, len(bids))):
            bq += wts[i] * self._num(bids[i][1])
        for i in range(min(3, len(asks))):
            aq += wts[i] * self._num(asks[i][1])
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        # 2) microprice tilt
        b1 = self._num(bids[0][1]) if bids else 0.0
        a1 = self._num(asks[0][1]) if asks else 0.0
        if b1 + a1 > 0:
            micro = (bid * a1 + ask * b1) / (b1 + a1)
            tilt = (micro - mid) / (0.5 * spread)
        else:
            tilt = 0.0
        tilt = max(-1.0, min(1.0, tilt))

        # 3) recent signed trade flow (last 8 trades, recency-weighted)
        vols = obs.get("trade_volumes") or []
        flow = 0.0
        if len(vols) > 0:
            recent = vols[-8:]
            n = len(recent)
            num = 0.0
            den = 0.0
            for j, v in enumerate(recent):
                v = self._num(v)
                w = 0.7 ** (n - 1 - j)
                num += w * v
                den += w * abs(v)
            flow = num / den if den > 0 else 0.0

        # 4) short-term momentum and mean reversion
        mom = (self.ema_fast - self.ema_slow) / vol
        mom = max(-2.0, min(2.0, mom)) / 2.0
        z = (mid - self.ema_slow) / (2.5 * vol)
        rev = -max(-1.0, min(1.0, z)) if abs(z) > 1.0 else 0.0

        signal = 0.35 * imb + 0.25 * tilt + 0.30 * flow + 0.15 * mom + 0.20 * rev
        signal = max(-1.0, min(1.0, signal))

        # ---------------- target position ----------------
        if abs(signal) < 0.12:
            target = 0
        else:
            mag = min(1.0, (abs(signal) - 0.12) / 0.5)
            units = int(math.ceil(mag * (self.max_pos / self.unit)))
            target = int(np.sign(signal)) * units * self.unit
        target = max(-self.max_pos, min(self.max_pos, target))

        # re-entry block after forced exits (keeps holds short)
        if step < self.block_until and target != 0 and np.sign(target) == self.block_side:
            target = 0

        # ---------------- exits on the open position ----------------
        if pos != 0:
            held = step - self.entry_step
            side = 1 if pos > 0 else -1
            pnl_ps = (mid - self.entry_price) * side
            stop = 2.5 * vol + spread
            take = 3.0 * vol + spread

            if held >= self.max_hold:
                target = 0
                self.block_side = side
                self.block_until = step + 3
            elif pnl_ps < -stop:
                target = 0
                self.block_side = side
                self.block_until = step + 3
            elif pnl_ps > take:
                # take profit: cut at least half, don't add
                half = int(abs(pos) // 2)
                if np.sign(target) == side:
                    target = side * min(abs(target), half)
                else:
                    target = min(target, 0) if side > 0 else max(target, 0)
            elif held >= 5 and np.sign(target) == side and abs(target) > abs(pos):
                # don't pyramid late into an aging position
                target = pos

        # ---------------- activity guarantee ----------------
        idle = step - self.last_change_step
        if target == pos and idle >= 2:
            if pos != 0:
                # trim toward flat (also shortens holding)
                target = pos - int(np.sign(pos)) * min(abs(pos), 5)
            else:
                d = 1 if signal >= 0 else -1
                if step < self.block_until and d == self.block_side:
                    d = -d
                target = d * 5

        delta = target - pos
        if delta == 0:
            return []

        # ---------------- order generation ----------------
        orders = []
        n_cap = max(1, min(self.max_orders, self.orders_cap))
        remaining = abs(delta)
        if delta > 0:
            px = self._round_tick(ask + (self.tick if remaining > a1 else 0.0))
            sd = "buy"
        else:
            px = self._round_tick(bid - (self.tick if remaining > b1 else 0.0))
            sd = "sell"
        if px <= 0:
            return []
        while remaining > 0 and len(orders) < n_cap:
            q = min(self.max_qty, remaining)
            orders.append({"side": sd, "type": "limit", "price": float(px), "qty": int(q)})
            remaining -= q
        return orders
