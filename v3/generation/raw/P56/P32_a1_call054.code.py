import math
import numpy as np


class Strategy:
    """
    I've seen this movie four times; it ends badly.
    Sell rallies to the optimists in small clips, cover when the floor gives way,
    buy only after a true panic has exhausted itself, and never bet the house.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Small exposure: well under what the broker would let me carry.
        self.short_cap = max(1, int(self.max_pos * 0.40))
        self.long_cap = max(1, int(self.max_pos * 0.30))
        self.core_short = max(1, int(self.max_pos * 0.05))
        self.clip = max(1, min(self.max_qty, 5))

        self.warmup = 25
        self.window = 50
        self.scale_n = 30.0

        self.mids = []
        self.vols = []
        self.slow = None
        self.fast = None
        self.var = None

        self.last_pos = 0
        self.last_cash = None
        self.entry = None

        self.target = 0
        self.mode = "wait"          # wait, short, panic, long
        self.panic_low = None
        self.panic_high = None
        self.since_low = 0
        self.mode_age = 0
        self.cooldown = 0

    # ---------- bookkeeping ----------

    def _track_entry(self, pos, cash, mid):
        if self.last_cash is None:
            self.entry = mid if pos != 0 else None
        else:
            dq = pos - self.last_pos
            if dq != 0:
                px = -(cash - self.last_cash) / dq
                if not math.isfinite(px) or px <= 0:
                    px = mid
                if pos == 0:
                    self.entry = None
                elif self.last_pos == 0 or self.last_pos * pos < 0:
                    self.entry = px
                elif abs(pos) > abs(self.last_pos) and self.entry is not None:
                    self.entry = (self.entry * abs(self.last_pos)
                                  + px * abs(dq)) / abs(pos)
        self.last_pos = pos
        self.last_cash = cash

    def _update_stats(self, mid):
        if self.slow is None:
            self.slow = mid
            self.fast = mid
            self.var = (2.0 * self.tick) ** 2
        else:
            d = mid - self.mids[-1]
            self.slow += 0.025 * (mid - self.slow)
            self.fast += 0.25 * (mid - self.fast)
            self.var += 0.03 * (d * d - self.var)
        self.mids.append(mid)
        self.vols.append(max(math.sqrt(max(self.var, 0.0)), 0.5 * self.tick))
        if len(self.mids) > 400:
            self.mids = self.mids[-200:]
            self.vols = self.vols[-200:]

    def _flow(self, obs):
        v = list(obs.get("trade_volumes") or [])[-20:]
        total = sum(abs(x) for x in v)
        return float(sum(v)) / total if total > 0 else 0.0

    def _set_mode(self, mode):
        self.mode = mode
        self.mode_age = 0

    # ---------- the view of the world ----------

    def _decide(self, mid, pos, flow):
        vol = self.vols[-1]
        # Volatility from before the move, so a crash does not hide itself.
        calm = self.vols[-min(len(self.vols), 30)]
        unit = max(vol * math.sqrt(self.scale_n), 3.0 * self.tick)
        calm_unit = max(calm * math.sqrt(self.scale_n), 3.0 * self.tick)

        recent = self.mids[-self.window:]
        high = max(recent)
        drop = high - mid
        stretch = (mid - self.slow) / unit
        self.mode_age += 1
        if self.cooldown > 0:
            self.cooldown -= 1

        # A real panic: a violent fall, with everybody at the exit door.
        is_panic = (drop > 3.0 * calm_unit
                    and mid <= min(recent) + 0.5 * vol
                    and flow < -0.15)
        if is_panic and self.mode in ("wait", "short"):
            self._set_mode("panic")
            self.panic_low = mid
            self.panic_high = high
            self.since_low = 0

        if self.mode == "panic":
            # Pay myself on the shorts, then wait for the screaming to stop.
            self.target = 0
            if mid < self.panic_low:
                self.panic_low = mid
                self.since_low = 0
            else:
                self.since_low += 1
            if (self.since_low >= 5 and mid > self.panic_low + vol
                    and flow > -0.10 and pos >= 0):
                self._set_mode("long")
                self.target = self.long_cap
            elif self.mode_age > 80:
                self._set_mode("wait")
            return False if self.mode == "long" else pos < 0

        if self.mode == "long":
            fall = max(self.panic_high - self.panic_low, unit)
            broke = mid < self.panic_low - vol
            recovered = mid > self.panic_low + 0.45 * fall
            if broke or recovered or self.mode_age > 90:
                self.target = 0
                self._set_mode("wait")
                self.cooldown = 15 if broke else 0
                return broke
            self.target = self.long_cap
            return False

        # Still holding leftovers of a dead-cat bounce: hand them to the bulls.
        if pos > 0:
            self.target = 0
            return self.cooldown > 0 or self.mode_age > 15

        # The rally may last longer than I expect. Losses stay small.
        if pos < 0 and self.entry is not None:
            pain = mid - self.entry
            if pain > 2.2 * unit and self.cooldown == 0:
                self.target = -(abs(pos) // 2)
                self.cooldown = 40
                self._set_mode("short")
                return True
        if self.cooldown > 0:
            self.target = max(self.target, -self.short_cap)
            return self.target > pos

        # Sell strength in layers; the full size only once the rally tires.
        tired = self.fast >= mid or flow < 0.05
        want = 0
        if stretch > 0.5:
            want = int(0.30 * self.short_cap)
        if stretch > 1.0:
            want = int(0.60 * self.short_cap)
        if stretch > 1.6 and tired:
            want = self.short_cap

        if want > 0:
            self.target = min(self.target, -want)
            self._set_mode("short")
        elif stretch < -1.1:
            # The floor creaks: bank most of it, keep a little for the collapse.
            self.target = max(self.target, -self.core_short)
        elif self.mode == "wait" and self.mode_age > 20:
            # Even on a quiet day I do not trust the floor.
            self.target = min(self.target, -self.core_short)
        return False

    # ---------- execution ----------

    def _orders(self, pos, bid, ask, urgent):
        diff = self.target - pos
        if diff == 0:
            return []
        side = "buy" if diff > 0 else "sell"
        left = abs(diff)
        orders = []

        if urgent:
            # At the exit, pay the spread, but not any price they ask.
            left = min(left, 2 * self.max_qty)
            px = ask + 2 * self.tick if side == "buy" else bid - 2 * self.tick
            while left > 0 and len(orders) < self.max_orders:
                q = min(left, self.max_qty)
                orders.append(self._limit(side, px, q))
                left -= q
            return orders

        # Otherwise be patient: let the optimists come to me.
        wide = (ask - bid) > 2.5 * self.tick
        for level in range(3):
            if left <= 0 or len(orders) >= self.max_orders:
                break
            q = min(left, self.clip)
            if side == "sell":
                px = ask + level * self.tick - (self.tick if wide else 0.0)
            else:
                px = bid - level * self.tick + (self.tick if wide else 0.0)
            orders.append(self._limit(side, px, q))
            left -= q
        return orders

    def _limit(self, side, price, qty):
        price = max(self.tick, round(round(price / self.tick) * self.tick, 6))
        return {"side": side, "type": "limit",
                "price": float(price), "qty": int(qty)}

    def on_tick(self, obs: dict) -> list[dict]:
        mid = obs.get("mid")
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        if mid is None or bid is None or ask is None:
            return []
        mid, bid, ask = float(mid), float(bid), float(ask)
        if not (math.isfinite(mid) and math.isfinite(bid) and math.isfinite(ask)):
            return []
        if mid <= 0 or bid <= 0 or ask <= bid:
            return []

        pos = int(obs.get("position", 0) or 0)
        cash = float(obs.get("cash", 0.0) or 0.0)

        self._track_entry(pos, cash, mid)
        self._update_stats(mid)
        if len(self.mids) < self.warmup:
            return []

        urgent = self._decide(mid, pos, self._flow(obs))
        self.target = int(max(-self.short_cap, min(self.long_cap, self.target)))
        return self._orders(pos, bid, ask, urgent)
