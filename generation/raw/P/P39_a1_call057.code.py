import math
import numpy as np


class Strategy:
    """
    Short-vol premium collector, 2017 style.
    Sell the quiet: quote both sides of a calm range, fade the edges,
    collect the spread like theta. Watch the steamroller: the moment
    realized vol spikes against its baseline, dump everything at market
    and sit out until things calm down again.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Volatility state
        self.last_mid = None
        self.fast_var = None
        self.slow_var = None
        self.fast_alpha = 2.0 / (8 + 1)
        self.slow_alpha = 2.0 / (200 + 1)
        self.mids = []
        self.mid_window = 60

        # Range center (where we believe price wants to sit in calm markets)
        self.center = None
        self.center_alpha = 2.0 / (40 + 1)

        # Regime parameters
        self.warmup = 30
        self.spike_ratio = 2.6        # fast vol / slow vol to declare panic
        self.calm_ratio = 1.4         # must drop below this to re-enter
        self.jump_sigmas = 6.0        # single-step move in slow sigmas = panic
        self.spread_blowout = 4.0     # spread vs typical spread = panic
        self.cooldown_len = 40
        self.cooldown = 0
        self.panic = False

        # Typical spread tracker
        self.avg_spread = None

        # Drawdown stop (the steamroller can also come slowly)
        self.peak_equity = None
        self.max_drawdown = None      # set after first price seen

        # Quoting parameters
        self.levels = 3
        self.skew_ticks = 6.0         # inventory skew at full position
        self.fade_strength = 0.35     # how much to lean against moves off center

    # ------------------------------------------------------------------ utils
    def _round_down(self, p):
        return math.floor(p / self.tick + 1e-9) * self.tick

    def _round_up(self, p):
        return math.ceil(p / self.tick - 1e-9) * self.tick

    def _flatten(self, position):
        orders = []
        remaining = abs(int(position))
        side = "sell" if position > 0 else "buy"
        n = 0
        while remaining > 0 and n < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
            n += 1
        return orders

    # -------------------------------------------------------------- main loop
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = obs.get("mid")
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        position = int(obs.get("position", 0) or 0)
        cash = float(obs.get("cash", 0.0) or 0.0)

        if mid is None or not np.isfinite(mid) or mid <= 0:
            return self._flatten(position) if position != 0 else []

        have_book = (
            best_bid is not None and best_ask is not None
            and np.isfinite(best_bid) and np.isfinite(best_ask)
            and best_bid > 0 and best_ask > best_bid
        )
        spread = (best_ask - best_bid) if have_book else None

        # ---------------- update volatility estimates
        ret = 0.0
        if self.last_mid is not None and self.last_mid > 0:
            ret = math.log(mid / self.last_mid)
        self.last_mid = mid
        r2 = ret * ret

        if self.fast_var is None:
            self.fast_var = r2
            self.slow_var = max(r2, 1e-10)
        else:
            self.fast_var += self.fast_alpha * (r2 - self.fast_var)
            # Slow baseline learns slower while in panic so a crash
            # doesn't instantly become "the new normal"
            a = self.slow_alpha * (0.25 if self.panic else 1.0)
            self.slow_var += a * (r2 - self.slow_var)
            self.slow_var = max(self.slow_var, 1e-10)

        self.mids.append(mid)
        if len(self.mids) > self.mid_window:
            self.mids.pop(0)

        if self.center is None:
            self.center = mid
        else:
            self.center += self.center_alpha * (mid - self.center)

        if spread is not None:
            if self.avg_spread is None:
                self.avg_spread = spread
            else:
                self.avg_spread += 0.02 * (spread - self.avg_spread)

        equity = cash + position * mid
        if self.peak_equity is None:
            self.peak_equity = equity
            # allow roughly a 2% move against a full position before stopping
            self.max_drawdown = max(0.02 * mid * self.max_pos, 50 * self.tick * self.max_pos / 10.0)
        self.peak_equity = max(self.peak_equity, equity)

        step = int(obs.get("step", 0) or 0)
        fast_sig = math.sqrt(max(self.fast_var, 0.0))
        slow_sig = math.sqrt(self.slow_var)
        ratio = fast_sig / slow_sig if slow_sig > 0 else 1.0

        # ---------------- steamroller detection
        spike = False
        if step >= self.warmup:
            if ratio > self.spike_ratio:
                spike = True
            if abs(ret) > self.jump_sigmas * slow_sig and abs(ret) > 2 * self.tick / mid:
                spike = True
            if (spread is not None and self.avg_spread is not None
                    and self.avg_spread > 0 and spread > self.spread_blowout * self.avg_spread
                    and spread > 3 * self.tick):
                spike = True
            if len(self.mids) >= 20:
                window = self.mids[-20:]
                rng = (max(window) - min(window)) / mid
                if rng > 12.0 * slow_sig * math.sqrt(20) and rng > 6 * self.tick / mid:
                    spike = True
            if self.peak_equity - equity > self.max_drawdown:
                spike = True
                self.peak_equity = equity  # reset after taking the hit

        if spike:
            self.panic = True
            self.cooldown = self.cooldown_len

        if self.panic:
            # Everything closed at once. No heroics.
            if position != 0:
                return self._flatten(position)
            if self.cooldown > 0:
                self.cooldown -= 1
                return []
            if ratio < self.calm_ratio:
                self.panic = False
            else:
                return []

        if not have_book:
            return []

        # ---------------- calm regime: sell the quiet range
        warm = step >= self.warmup
        size_scale = 1.0 if warm else 0.3

        inv = position / float(self.max_pos)
        sigma_px = max(slow_sig * mid, self.tick)

        # Fair value leans back toward the range center (fear is overpriced,
        # moves revert in calm markets) and away from our inventory.
        deviation = mid - self.center
        fair = mid - self.fade_strength * deviation
        fair -= inv * self.skew_ticks * self.tick

        # Half-width: earn at least a tick, widen modestly with vol
        half = max(self.tick, 0.6 * sigma_px, 0.5 * spread)
        # Calm-ness tightens quotes; nervousness widens them
        half *= (1.0 + max(0.0, ratio - 1.0))

        bid_px = self._round_down(fair - half)
        ask_px = self._round_up(fair + half)

        # Improve inside the spread when there's room, but never cross
        if spread > 2 * self.tick + 1e-9:
            bid_px = min(bid_px, best_bid + self.tick) if bid_px > best_bid else bid_px
            ask_px = max(ask_px, best_ask - self.tick) if ask_px < best_ask else ask_px
        bid_px = min(bid_px, self._round_down(best_ask - self.tick))
        ask_px = max(ask_px, self._round_up(best_bid + self.tick))
        if ask_px <= bid_px:
            ask_px = bid_px + self.tick

        orders = []
        buy_room = self.max_pos - position
        sell_room = self.max_pos + position

        # Lean size: heavier on the side that reduces inventory
        buy_mult = max(0.2, 1.0 - inv)   # long -> buy less
        sell_mult = max(0.2, 1.0 + inv)  # short -> sell less

        per_side = max(1, min(self.levels, self.max_orders // 2))
        step_ticks = max(1, int(round(0.5 * sigma_px / self.tick)))

        for i in range(per_side):
            if buy_room <= 0:
                break
            q = int(round(self.max_qty * size_scale * min(1.0, buy_mult) * (1.0 if i == 0 else 0.8)))
            q = max(1, min(q, self.max_qty, buy_room))
            px = round(bid_px - i * step_ticks * self.tick, 2)
            if px <= 0:
                break
            orders.append({"side": "buy", "type": "limit", "price": px, "qty": q})
            buy_room -= q

        for i in range(per_side):
            if sell_room <= 0:
                break
            q = int(round(self.max_qty * size_scale * min(1.0, sell_mult) * (1.0 if i == 0 else 0.8)))
            q = max(1, min(q, self.max_qty, sell_room))
            px = round(ask_px + i * step_ticks * self.tick, 2)
            orders.append({"side": "sell", "type": "limit", "price": px, "qty": q})
            sell_room -= q

        # If inventory gets heavy even in calm, take some off at market
        # (picking up coins is fine; carrying a sack of them isn't)
        if abs(position) > 0.8 * self.max_pos and len(orders) < self.max_orders:
            side = "sell" if position > 0 else "buy"
            q = min(self.max_qty, abs(position) - int(0.6 * self.max_pos))
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": int(q)})

        return orders[: self.max_orders]
