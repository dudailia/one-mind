# Strategy: Equity-curve trend follower that holds a directional bet, flips it when its own mark-to-market PnL trends down, sizes it from PnL confidence and drawdown from the equity high-water mark, and keeps trading through constant rebalancing.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.e0 = None
        self.prev_equity = None
        self.prev_pos = None
        self.prev_mid = None
        self.hwm = None

        self.ema_r_fast = 0.0      # per-share PnL rate, fast
        self.ema_r_slow = 0.0      # per-share PnL rate, slow
        self.vol = None            # EMA of |mid change|
        self.bias = 1 if np.random.rand() < 0.5 else -1
        self.last_flip = -1000
        self.bad_streak = 0
        self.idle = 0
        self.last_target = 0

    # ---------- helpers ----------
    def _mid(self, obs):
        mid = obs.get("mid")
        try:
            mid = float(mid)
        except (TypeError, ValueError):
            mid = float("nan")
        if not math.isfinite(mid) or mid <= 0:
            bb, ba = obs.get("best_bid"), obs.get("best_ask")
            try:
                bb, ba = float(bb), float(ba)
                if math.isfinite(bb) and math.isfinite(ba) and bb > 0 and ba > 0:
                    mid = 0.5 * (bb + ba)
            except (TypeError, ValueError):
                pass
        if not math.isfinite(mid) or mid <= 0:
            tp = obs.get("trade_prices") or []
            if len(tp) > 0:
                mid = float(tp[-1])
        return mid

    def _rnd(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        mid = self._mid(obs)
        if not math.isfinite(mid) or mid <= 0:
            return []

        equity = cash + pos * mid
        if self.e0 is None:
            self.e0 = equity
            self.prev_equity = equity
            self.prev_pos = pos
            self.prev_mid = mid
            self.hwm = equity
            self.vol = max(mid * 0.0005, self.tick)

        # activity tracking
        if pos != self.prev_pos:
            self.idle = 0
        else:
            self.idle += 1

        # ---- PnL dynamics (primary driver) ----
        d_eq = equity - self.prev_equity
        held = self.prev_pos
        dmid = abs(mid - self.prev_mid)
        self.vol = 0.97 * self.vol + 0.03 * max(dmid, self.tick * 0.5)

        if held != 0:
            r = d_eq / abs(held)   # PnL per share held: how well our bet is doing
            self.ema_r_fast = 0.75 * self.ema_r_fast + 0.25 * r
            self.ema_r_slow = 0.95 * self.ema_r_slow + 0.05 * r
        else:
            self.ema_r_fast *= 0.9
            self.ema_r_slow *= 0.97

        self.hwm = max(self.hwm, equity)
        drawdown = self.hwm - equity
        pnl = equity - self.e0

        vs = max(self.vol, 1e-9)
        z_fast = self.ema_r_fast / vs
        z_slow = self.ema_r_slow / vs

        # Losing bet -> flip direction (equity-curve stop / reversal)
        if held != 0 and z_fast < -0.35:
            self.bad_streak += 1
        else:
            self.bad_streak = max(0, self.bad_streak - 1)

        cooldown = 6
        if self.bad_streak >= 3 and step - self.last_flip >= cooldown:
            self.bias = -self.bias
            self.last_flip = step
            self.bad_streak = 0
            self.ema_r_fast = 0.0
            self.ema_r_slow *= -0.5

        # ---- sizing from PnL confidence and drawdown ----
        conf = 1.0 + 0.6 * math.tanh(z_slow * 2.0) + 0.3 * math.tanh(z_fast)
        conf = min(max(conf, 0.25), 1.8)

        dd_unit = max(self.max_pos * vs * 25.0, 1e-6)
        dd_factor = 1.0 / (1.0 + drawdown / dd_unit)

        # session PnL cushion: allow a bit more size when well in profit
        cushion = 1.0 + 0.2 * math.tanh(pnl / dd_unit)

        base = 0.5 * self.max_pos
        size = base * conf * dd_factor * cushion

        # activity wiggle: small periodic rebalance so position always moves
        wiggle = 4 if (step // 3) % 2 == 0 else -4
        target = self.bias * size + wiggle
        target = int(round(min(max(target, -self.max_pos), self.max_pos)))

        # ---- risk: wide spread / thin book -> shrink but keep trading ----
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        best_bid = float(bids[0][0]) if len(bids) > 0 else mid - self.tick
        best_ask = float(asks[0][0]) if len(asks) > 0 else mid + self.tick
        spread = best_ask - best_bid
        if spread > max(30 * self.tick, mid * 0.01):
            target = int(round(target * 0.5))

        # reference-band approximation for limit prices
        tp = obs.get("trade_prices") or []
        ref = float(np.mean(tp)) if len(tp) > 0 else mid
        band_lo, band_hi = ref * 0.955, ref * 1.045

        orders = []
        diff = target - pos

        # force motion if idle too long or diff tiny
        if diff == 0 and self.idle >= 2:
            diff = 2 if pos < self.max_pos - 2 else -2
            if abs(pos + diff) > self.max_pos:
                diff = -diff

        if diff != 0:
            side = "buy" if diff > 0 else "sell"
            qty_total = abs(diff)
            # aggressive when far from target or idle; passive otherwise
            aggressive = qty_total >= 8 or self.idle >= 2 or step - self.last_flip <= 1
            remaining = qty_total
            n = 0
            while remaining > 0 and n < self.max_orders - 2:
                q = min(remaining, self.max_qty)
                if aggressive:
                    orders.append({"side": side, "type": "market", "qty": int(q)})
                else:
                    if side == "buy":
                        px = best_bid + (self.tick if spread > 2 * self.tick else 0.0)
                    else:
                        px = best_ask - (self.tick if spread > 2 * self.tick else 0.0)
                    px = min(max(px, band_lo), band_hi)
                    orders.append({"side": side, "type": "limit",
                                   "price": self._rnd(px), "qty": int(q)})
                remaining -= q
                n += 1

        # light two-sided passive layer around position (capture spread, extra activity)
        projected = pos + (diff if diff else 0)
        layer = 2
        if projected + layer <= self.max_pos and spread >= 2 * self.tick:
            px = min(max(best_bid, band_lo), band_hi)
            orders.append({"side": "buy", "type": "limit", "price": self._rnd(px), "qty": layer})
        if projected - layer >= -self.max_pos and spread >= 2 * self.tick:
            px = min(max(best_ask, band_lo), band_hi)
            orders.append({"side": "sell", "type": "limit", "price": self._rnd(px), "qty": layer})

        orders = orders[: self.max_orders]

        self.prev_equity = equity
        self.prev_pos = pos
        self.prev_mid = mid
        self.last_target = target
        return orders
