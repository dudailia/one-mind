# Strategy: Volatility-normalized EMA trend plus trade-flow signal with hysteresis entries, a 10-step minimum and 50-step maximum hold, signal-scaled position sizing, a stop-loss, and small rebalancing trades so the position changes at least every few steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.ema_f = None
        self.ema_s = None
        self.vol = None
        self.last_mid = None
        self.a_f = 2.0 / (10 + 1)
        self.a_s = 2.0 / (40 + 1)
        self.a_v = 0.05

        self.dir = 0            # current trade direction (+1 long, -1 short, 0 flat)
        self.hold = 0           # steps since entry
        self.entry_price = None
        self.cooldown = 0
        self.last_pos = 0
        self.idle = 0
        self.min_hold = 10
        self.max_hold = 50
        self.enter_th = 0.25
        self.exit_th = 0.05

    # ------------------------------------------------------------------
    def _signal(self, obs, mid):
        # Trend: fast vs slow EMA difference, normalized by volatility
        denom = max(self.vol, self.tick) * math.sqrt(20.0)
        trend = (self.ema_f - self.ema_s) / denom

        # Trade flow over the last ~20 trades
        vols = obs.get("trade_volumes") or []
        recent = vols[-20:]
        if len(recent) > 0:
            arr = np.asarray(recent, dtype=float)
            tot = float(np.sum(np.abs(arr)))
            flow = float(np.sum(arr)) / (tot + 1.0)
        else:
            flow = 0.0

        # Book imbalance (top 3 levels)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = sum(float(q) for _, q in bids[:3]) if bids else 0.0
        aq = sum(float(q) for _, q in asks[:3]) if asks else 0.0
        imb = (bq - aq) / (bq + aq + 1.0)

        return 0.6 * math.tanh(trend) + 0.3 * flow + 0.1 * imb

    # ------------------------------------------------------------------
    def _clip_qty(self, side, qty, pos):
        if side == "buy":
            room = self.max_pos - pos
        else:
            room = self.max_pos + pos
        return int(max(0, min(qty, self.max_qty, room)))

    # ------------------------------------------------------------------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        pos = int(obs.get("position", 0))
        mid = obs.get("mid")
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")

        if mid is None or not np.isfinite(mid) or mid <= 0:
            if self.last_mid is None:
                return []
            mid = self.last_mid
        mid = float(mid)

        # Idle tracking
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # Update indicators
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
            self.vol = self.tick
        else:
            d = abs(mid - self.last_mid)
            self.vol = (1 - self.a_v) * self.vol + self.a_v * d
            self.ema_f += self.a_f * (mid - self.ema_f)
            self.ema_s += self.a_s * (mid - self.ema_s)
        self.last_mid = mid
        vol = max(self.vol, self.tick)

        s = self._signal(obs, mid)

        # ---------------- Direction state machine ----------------
        if self.cooldown > 0:
            self.cooldown -= 1

        if self.dir != 0:
            self.hold += 1
            adverse = self.dir * (mid - self.entry_price) if self.entry_price else 0.0
            stop = -3.0 * vol * math.sqrt(self.hold + 10.0)
            if adverse < stop:
                self.dir = 0
                self.hold = 0
                self.cooldown = 4
            elif self.hold >= self.max_hold:
                self.dir = 0
                self.hold = 0
                self.cooldown = 2
            elif self.hold >= self.min_hold:
                if self.dir * s < -self.enter_th:
                    # flip
                    self.dir = -self.dir
                    self.hold = 0
                    self.entry_price = mid
                elif self.dir * s < self.exit_th:
                    self.dir = 0
                    self.hold = 0
                    self.cooldown = 1
        if self.dir == 0 and self.cooldown == 0:
            if s > self.enter_th:
                self.dir = 1
                self.hold = 0
                self.entry_price = mid
            elif s < -self.enter_th:
                self.dir = -1
                self.hold = 0
                self.entry_price = mid

        # ---------------- Target position ----------------
        if self.dir != 0:
            strength = max(0.0, self.dir * s)
            frac = 0.3 + 0.7 * min(1.0, strength / 0.8)
            # Taper as the trade ages toward the max hold
            if self.hold > 35:
                frac *= max(0.3, 1.0 - (self.hold - 35) / 20.0)
            target = int(self.dir * round(frac * self.max_pos))
        else:
            target = 0
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        orders = []

        have_book = (best_bid is not None and best_ask is not None
                     and np.isfinite(best_bid) and np.isfinite(best_ask)
                     and best_ask > best_bid > 0)

        def add(side, typ, qty, price=None):
            q = self._clip_qty(side, qty, pos)
            if q <= 0 or len(orders) >= self.max_orders:
                return
            o = {"side": side, "type": typ, "qty": q}
            if typ == "limit":
                o["price"] = round(round(price / self.tick) * self.tick, 2)
            orders.append(o)

        if abs(diff) >= 5 or (abs(diff) > 0 and not have_book):
            side = "buy" if diff > 0 else "sell"
            add(side, "market", abs(diff))
        elif abs(diff) > 0:
            side = "buy" if diff > 0 else "sell"
            if self.idle >= 2:
                add(side, "market", abs(diff))
            else:
                px = best_bid if side == "buy" else best_ask
                add(side, "limit", abs(diff), px)
        else:
            # On target: keep the position active with a small rebalance
            if self.idle >= 2:
                if pos > 0:
                    add("sell", "market", 2)
                elif pos < 0:
                    add("buy", "market", 2)
                else:
                    side = "buy" if s >= 0 else "sell"
                    add(side, "market", 1)
            elif have_book and target != 0:
                # Passive dip-buy / rally-sell around target to pick up cheap fills
                if target > 0:
                    add("buy", "limit", 2, best_bid)
                else:
                    add("sell", "limit", 2, best_ask)

        return orders
