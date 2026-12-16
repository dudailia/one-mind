# Strategy: Runs a trend-following and a mean-reversion model side by side on paper, scores each by its decayed recent virtual PnL, and trades FLSH toward the target position of whichever model is currently earning more (with hysteresis), mixing passive quotes, aggressive orders and anti-idle nudges so the position keeps changing.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # indicator state
        self.ema_fast = None
        self.ema_slow = None
        self.ema_mr = None
        self.var_mr = None
        self.vol = None
        self.prev_mid = None

        self.a_fast = 2.0 / (8 + 1)
        self.a_slow = 2.0 / (40 + 1)
        self.a_mr = 2.0 / (25 + 1)
        self.a_vol = 2.0 / (50 + 1)

        # virtual sub-strategy bookkeeping
        self.sig_trend_prev = 0.0
        self.sig_mr_prev = 0.0
        self.pnl_trend = 0.0
        self.pnl_mr = 0.0
        self.pnl_decay = 0.97
        self.mode = "trend"
        self.hysteresis = 0.15  # in units of vol-normalized pnl

        # activity tracking
        self.last_pos = 0
        self.idle = 0
        self.warmup = 10

    # ------------------------------------------------------------------ helpers
    def _clamp(self, x, lo, hi):
        return lo if x < lo else hi if x > hi else x

    def _round_px(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _valid(self, x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    # ------------------------------------------------------------------ main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        pos = int(obs.get("position", 0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        mid = obs.get("mid")
        trades = obs.get("trade_prices") or []

        if not self._valid(mid):
            if self._valid(best_bid) and self._valid(best_ask):
                mid = 0.5 * (best_bid + best_ask)
            elif trades:
                mid = float(trades[-1])
            elif self.prev_mid is not None:
                mid = self.prev_mid
            else:
                return []
        mid = float(mid)
        have_bid = self._valid(best_bid)
        have_ask = self._valid(best_ask)

        # idle tracking
        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        # ---------------------------------------------------------- indicators
        if self.ema_fast is None:
            self.ema_fast = self.ema_slow = self.ema_mr = mid
            self.var_mr = (mid * 0.001) ** 2
            self.vol = mid * 0.0005
            self.prev_mid = mid

        dm = mid - self.prev_mid
        self.vol = (1 - self.a_vol) * self.vol + self.a_vol * abs(dm)
        vol = max(self.vol, self.tick * 0.5)

        # update virtual pnl with signals held over the last step (vol-normalized)
        self.pnl_trend = self.pnl_decay * self.pnl_trend + self.sig_trend_prev * dm / vol
        self.pnl_mr = self.pnl_decay * self.pnl_mr + self.sig_mr_prev * dm / vol

        self.ema_fast += self.a_fast * (mid - self.ema_fast)
        self.ema_slow += self.a_slow * (mid - self.ema_slow)
        dev = mid - self.ema_mr
        self.ema_mr += self.a_mr * dev
        self.var_mr = (1 - self.a_mr) * self.var_mr + self.a_mr * dev * dev
        std = max(math.sqrt(max(self.var_mr, 0.0)), self.tick)

        # trade-flow imbalance as a small trend helper
        vols = obs.get("trade_volumes") or []
        flow = 0.0
        if vols:
            recent = np.asarray(vols[-15:], dtype=float)
            tot = np.sum(np.abs(recent))
            if tot > 0:
                flow = float(np.sum(recent) / tot)

        trend_raw = (self.ema_fast - self.ema_slow) / (vol * 3.0)
        sig_trend = math.tanh(trend_raw + 0.3 * flow)
        z = dev / std
        sig_mr = -math.tanh(0.8 * z)

        self.sig_trend_prev = sig_trend
        self.sig_mr_prev = sig_mr
        self.prev_mid = mid

        # ---------------------------------------------------------- mode switch
        diff_pnl = self.pnl_trend - self.pnl_mr
        if self.mode == "trend" and diff_pnl < -self.hysteresis:
            self.mode = "mr"
        elif self.mode == "mr" and diff_pnl > self.hysteresis:
            self.mode = "trend"

        active_sig = sig_trend if self.mode == "trend" else sig_mr
        conf = 0.5 + 0.5 * math.tanh(abs(diff_pnl) / 2.0)

        if obs.get("step", 0) < self.warmup:
            target = 0
        else:
            target = int(round(self.max_pos * active_sig * conf))
        target = int(self._clamp(target, -self.max_pos, self.max_pos))

        # ---------------------------------------------------------- execution
        orders = []
        delta = target - pos

        # anti-idle: if nothing has changed for a couple of steps, nudge
        if delta == 0 and self.idle >= 2:
            direction = 1 if active_sig >= 0 else -1
            if abs(pos + direction * 2) > self.max_pos:
                direction = -direction
            delta = direction * 2

        if delta == 0:
            # still quote a tiny two-sided passive layer to pick up fills
            if have_bid and have_ask and pos < self.max_pos:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._round_px(best_bid), "qty": 1})
            if have_bid and have_ask and pos > -self.max_pos:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._round_px(best_ask), "qty": 1})
            return orders[: self.max_orders]

        side = "buy" if delta > 0 else "sell"
        remaining = abs(delta)
        urgent = remaining > 25 or self.idle >= 2

        # aggressive slice: market order to guarantee progress
        if urgent or remaining > 8:
            q = min(self.max_qty, remaining)
            if self.idle >= 2:
                q = max(1, min(q, remaining))
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q

        # passive / near-touch slices for the rest
        level = 0
        while remaining > 0 and len(orders) < self.max_orders and level < 4:
            q = min(self.max_qty, remaining)
            if side == "buy":
                if have_bid:
                    base = best_bid
                    spread_ok = have_ask and (best_ask - best_bid) > 1.5 * self.tick
                    px = base + self.tick if (level == 0 and spread_ok) else base - level * self.tick
                    if have_ask:
                        px = min(px, best_ask)
                else:
                    px = mid - level * self.tick
            else:
                if have_ask:
                    base = best_ask
                    spread_ok = have_bid and (best_ask - best_bid) > 1.5 * self.tick
                    px = base - self.tick if (level == 0 and spread_ok) else base + level * self.tick
                    if have_bid:
                        px = max(px, best_bid)
                else:
                    px = mid + level * self.tick
            px = self._round_px(px)
            if px > 0:
                orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
            remaining -= q
            level += 1

        return orders[: self.max_orders]
