import math
import numpy as np


class Strategy:
    """
    Nervous local fund manager, Mexico City, 1994.
    "I would rather miss the rally than ride the crash."

    Long or in cash, never short. Buys small and patiently, only after a long
    quiet stretch. Sells everything at market on a sharp drop, a volatility
    jump, a blown-out spread or a burst of heavy selling. After each scare he
    waits for calm, and each new scare makes him wait longer.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Never fully invested: half the limit is already a lot for him.
        self.full_target = max(1, int(self.max_pos * 0.5))
        self.clip = max(1, min(5, self.max_qty))

        self.warmup = 40
        self.base_calm_needed = 30
        self.calm_needed = self.base_calm_needed
        self.max_calm_needed = 150

        self.mids = []
        self.fast_vol = None
        self.slow_vol = None
        self.avg_spread = None
        self.slow_mean = None

        self.calm_score = 0.0
        self.fleeing = False
        self.peak = None
        self.entry_price = None
        self.last_pos = 0
        self.steps_waiting = 0
        self.quiet_since_scare = 0

    # ---------- helpers ----------

    def _round(self, price):
        return round(round(price / self.tick) * self.tick, 6)

    def _market(self, side, qty):
        orders = []
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": q})
            qty -= q
        return orders

    def _limit(self, side, price, qty):
        qty = int(min(qty, self.max_qty))
        price = self._round(price)
        if qty <= 0 or price <= 0:
            return []
        return [{"side": side, "type": "limit", "price": price, "qty": qty}]

    def _update_stats(self, mid, spread):
        if self.mids:
            move = abs(mid - self.mids[-1]) * 1.25  # mean abs move -> sigma
            if self.fast_vol is None:
                self.fast_vol = move
                self.slow_vol = move
            else:
                self.fast_vol += 0.18 * (move - self.fast_vol)
                # In a panic, do not let the crash become the new "normal".
                if len(self.mids) < self.warmup:
                    a = 0.06
                elif self.fleeing:
                    a = 0.008
                else:
                    a = 0.02
                self.slow_vol += a * (move - self.slow_vol)

        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-200:]

        if self.avg_spread is None:
            self.avg_spread = spread
        else:
            self.avg_spread += 0.03 * (spread - self.avg_spread)

        if self.slow_mean is None:
            self.slow_mean = mid
        else:
            self.slow_mean += 0.04 * (mid - self.slow_mean)

    def _drop(self, n):
        """How far price sits below its high of the last n steps."""
        window = self.mids[-(n + 1):]
        return max(window) - window[-1]

    def _selling_pressure(self, obs):
        vols = list(obs.get("trade_volumes") or [])[-20:]
        if len(vols) < 10:
            return 0.0
        total = float(sum(abs(v) for v in vols))
        if total <= 0:
            return 0.0
        return -float(sum(vols)) / total

    # ---------- main ----------

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        pos = int(obs.get("position", 0) or 0)

        # No proper two-sided market: that is itself a bad sign.
        if (mid is None or bid is None or ask is None
                or not math.isfinite(mid) or not math.isfinite(bid)
                or not math.isfinite(ask) or bid <= 0 or ask <= 0):
            self.calm_score = 0.0
            return self._market("sell", pos) if pos > 0 else []

        mid, bid, ask = float(mid), float(bid), float(ask)
        spread = max(ask - bid, self.tick)
        usual_spread = self.avg_spread if self.avg_spread is not None else spread
        self._update_stats(mid, spread)

        # Track average entry and the high since entry.
        if pos <= 0:
            self.peak = None
            self.entry_price = None
        else:
            if self.entry_price is None:
                self.entry_price = mid
            elif pos > self.last_pos:
                old = max(self.last_pos, 0)
                self.entry_price = (self.entry_price * old
                                    + mid * (pos - old)) / pos
            self.peak = mid if self.peak is None else max(self.peak, mid)
        self.last_pos = pos

        # He does not go short; clean it up if it ever happens.
        if pos < 0:
            return self._market("buy", -pos)

        if len(self.mids) < self.warmup or self.fast_vol is None:
            return self._market("sell", pos) if pos > 0 else []

        sigma = max(self.slow_vol, 0.6 * self.tick)
        fast = self.fast_vol
        vol_ratio = fast / sigma
        pressure = self._selling_pressure(obs)
        drop1 = max(0.0, self.mids[-2] - mid)
        drop5 = self._drop(5)
        drop20 = self._drop(20)

        # ---------- is this how it starts? ----------
        alarm = False
        if drop1 > max(4.5 * sigma, 3 * self.tick):
            alarm = True
        if drop5 > max(2.8 * sigma * math.sqrt(5), 4 * self.tick):
            alarm = True
        if drop20 > max(2.6 * sigma * math.sqrt(20), 6 * self.tick):
            alarm = True
        if vol_ratio > 2.3 and fast > 1.5 * self.tick:
            alarm = True
        if spread > max(3.5 * usual_spread, 5 * self.tick):
            alarm = True
        if pressure > 0.75 and drop5 > 1.5 * sigma * math.sqrt(5):
            alarm = True

        # Personal stops: from the high, and from what he paid.
        if pos > 0:
            trail = min(max(12.0 * sigma, 6 * self.tick), 0.03 * mid)
            trail = max(trail, 3 * self.tick)
            if self.peak is not None and self.peak - mid > trail:
                alarm = True
            loss = min(max(9.0 * sigma, 5 * self.tick), 0.02 * mid)
            loss = max(loss, 3 * self.tick)
            if self.entry_price is not None and self.entry_price - mid > loss:
                alarm = True

        if alarm:
            if not self.fleeing:
                # Each new scare leaves a scar: wait longer next time.
                self.calm_needed = min(self.max_calm_needed,
                                       int(self.calm_needed * 1.4) + 5)
            self.fleeing = True
            self.calm_score = 0.0
            self.steps_waiting = 0
            self.quiet_since_scare = 0
            return self._market("sell", pos)

        # Still holding something from a flight: finish the job.
        if self.fleeing and pos > 0:
            self.calm_score = 0.0
            return self._market("sell", pos)

        # ---------- measuring the calm ----------
        calm = (vol_ratio < 1.35
                and drop20 < 1.7 * sigma * math.sqrt(20) + self.tick
                and spread <= 2.0 * usual_spread + self.tick
                and pressure < 0.6)
        if calm:
            self.calm_score = min(self.calm_score + 1.0,
                                  self.calm_needed + 20.0)
        else:
            self.calm_score = max(0.0, self.calm_score - 3.0)

        # Memory fades, but very slowly.
        self.quiet_since_scare += 1
        if self.quiet_since_scare % 100 == 0:
            self.calm_needed = max(self.base_calm_needed,
                                   int(self.calm_needed * 0.85))

        # ---------- uneasy: no buying, lighten up politely ----------
        uneasy = (vol_ratio > 1.6
                  or pressure > 0.65
                  or drop20 > 2.0 * sigma * math.sqrt(20) + self.tick)
        if uneasy:
            self.steps_waiting = 0
            keep = self.full_target // 3
            if pos > keep:
                return self._limit("sell", max(ask - self.tick,
                                               bid + self.tick),
                                   pos - keep)
            return []

        # ---------- a good gain is for banking, not admiring ----------
        if pos > 0 and self.entry_price is not None:
            gain = mid - self.entry_price
            if gain > max(14.0 * sigma, 8 * self.tick):
                keep = self.full_target // 3
                if pos > keep:
                    return self._limit("sell", ask, pos - keep)
                return []

        # ---------- come back only after things have been calm ----------
        if self.calm_score < self.calm_needed:
            self.steps_waiting = 0
            return []
        self.fleeing = False

        # Never buy something sliding, never chase something running.
        band = 5.0 * sigma + self.tick
        if mid < self.slow_mean - 0.5 * band or mid > self.slow_mean + band:
            return []

        # Longer calm earns a larger position; elevated vol shrinks it.
        extra = min(1.0, (self.calm_score - self.calm_needed) / 20.0)
        target = self.full_target * (0.4 + 0.6 * extra)
        target = int(target / max(1.0, vol_ratio))
        want = target - pos
        if want <= 0:
            self.steps_waiting = 0
            return []

        qty = min(want, self.clip)
        self.steps_waiting += 1

        # Mostly patient at the bid; now and then he pays up for a tiny lot.
        if self.steps_waiting >= 12 and spread <= 1.5 * usual_spread:
            self.steps_waiting = 0
            return self._limit("buy", ask, min(qty, 3))

        price = bid
        if spread >= 3 * self.tick - 1e-9:
            price = bid + self.tick
        return self._limit("buy", price, qty)
