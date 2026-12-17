# Strategy: A conservative long-only family-office strategy that keeps a tiny watch position, buys only after a clear drawdown once seller-initiated flow starts to exhaust, holds the purchase for about 10 to 50 steps while trimming against short-term trade-sign pressure, and exits quickly at a small loss to avoid disasters.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.ema_fast = 0.0
        self.ema_slow = 0.0

        self.in_trade = False
        self.entry_step = 0
        self.entry_price = 0.0
        self.trade_size = 0
        self.cooldown_until = 0
        self.stop_exit = False

        self.last_pos = None
        self.steps_since_change = 0

        self.watch_size = 4    # tiny watch position: "we do very little"
        self.max_trade = 60    # never use the full allowance
        self.min_hold = 10
        self.max_hold = 50

    # ------------------------------------------------------------------ helpers
    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _imbalance(self, vols):
        if len(vols) == 0:
            return 0.0
        a = np.asarray(vols, dtype=float)
        tot = float(np.sum(np.abs(a)))
        if tot <= 0:
            return 0.0
        return float(np.sum(a)) / tot

    def _order(self, side, qty, obs, urgent=False):
        qty = int(min(max(qty, 0), self.max_qty))
        if qty <= 0:
            return None
        if urgent:
            return {"side": side, "type": "market", "qty": qty}
        if side == "buy":
            asks = obs.get("asks") or []
            if asks and asks[0][0] and asks[0][0] > 0:
                return {"side": "buy", "type": "limit", "price": self._rp(asks[0][0]), "qty": qty}
        else:
            bids = obs.get("bids") or []
            if bids and bids[0][0] and bids[0][0] > 0:
                return {"side": "sell", "type": "limit", "price": self._rp(bids[0][0]), "qty": qty}
        return {"side": side, "type": "market", "qty": qty}

    # ------------------------------------------------------------------ main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        mid = obs.get("mid")
        if mid is None or not (mid > 0) or math.isnan(mid):
            tp = obs.get("trade_prices") or []
            if not tp:
                return []
            mid = float(tp[-1])
        mid = float(mid)

        # activity bookkeeping
        if self.last_pos is None or pos != self.last_pos:
            self.steps_since_change = 0
        else:
            self.steps_since_change += 1
        self.last_pos = pos

        # price history
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]
        hist = np.asarray(self.mids[-300:], dtype=float)
        peak = float(np.max(hist))
        ref = float(np.mean(hist))
        dd = 1.0 - mid / peak if peak > 0 else 0.0
        disc = 1.0 - mid / ref if ref > 0 else 0.0

        if len(hist) > 5:
            r = np.diff(np.log(hist[-101:]))
            sigma = float(np.std(r)) if len(r) > 1 else 0.0
        else:
            sigma = 0.0
        thresh = max(0.006, 2.5 * sigma * math.sqrt(30.0))

        # trade-sign signals
        vols = obs.get("trade_volumes") or []
        imb_long = self._imbalance(vols)
        imb_short = self._imbalance(vols[-10:])
        self.ema_fast = 0.85 * self.ema_fast + 0.15 * imb_short
        self.ema_slow = 0.97 * self.ema_slow + 0.03 * imb_long

        # ---------------- regime: cash vs. bought-the-drawdown
        if self.in_trade:
            held = step - self.entry_step
            stop = mid < self.entry_price * (1.0 - thresh)
            timeout = held >= self.max_hold
            recovered = held >= self.min_hold and (
                mid >= ref or mid >= self.entry_price * (1.0 + 0.6 * thresh)
            )
            renewed_selling = held >= self.min_hold and self.ema_fast < -0.35 and mid < self.entry_price
            if stop or timeout or recovered or renewed_selling:
                self.in_trade = False
                self.stop_exit = bool(stop or renewed_selling)
                self.cooldown_until = step + (25 if self.stop_exit else 10)
        else:
            self.stop_exit = self.stop_exit and pos > self.watch_size + 6
            if (
                step >= 30
                and step >= self.cooldown_until
                and dd > thresh
                and disc > 0
                and self.ema_slow < -0.05          # sellers have dominated
                and self.ema_fast > self.ema_slow  # but selling is easing
                and imb_short > -0.2
            ):
                self.in_trade = True
                self.entry_step = step
                self.entry_price = mid
                cheap = dd / thresh - 1.0
                self.trade_size = int(min(self.max_trade, max(20, 20 + 25 * cheap)))

        # ---------------- target position (long only)
        if self.in_trade:
            # contrarian trim around the holding: add when sellers hit, trim into buyers
            tilt = int(round(-6.0 * self.ema_fast))
            target = self.trade_size + tilt
        else:
            tilt = int(round(-5.0 * self.ema_fast))
            target = self.watch_size + tilt
        target = int(max(0, min(self.max_pos, target, self.max_trade + 6)))

        orders = []
        diff = target - pos

        if diff != 0:
            urgent = (not self.in_trade) and self.stop_exit and diff < 0
            step_cap = 10 if urgent else (6 if self.in_trade else 3)
            if pos < 0:
                step_cap = 10
            qty = min(abs(diff), step_cap)
            side = "buy" if diff > 0 else "sell"
            remaining = qty
            while remaining > 0 and len(orders) < self.max_orders:
                q = min(remaining, self.max_qty)
                o = self._order(side, q, obs, urgent=urgent)
                if o is None:
                    break
                orders.append(o)
                remaining -= q
        elif self.steps_since_change >= 2:
            # never sit fully idle: a one-share rebalance nudge that reverts next step
            if pos > 0 and (step % 2 == 0 or pos >= self.max_trade):
                o = self._order("sell", 1, obs, urgent=True)
            elif pos < self.max_pos:
                o = self._order("buy", 1, obs, urgent=True)
            else:
                o = self._order("sell", 1, obs, urgent=True)
            if o is not None:
                orders.append(o)

        return orders
