# Strategy: A pit-local scalper that reads where recent trades printed against the current mid, fades whichever side is panicking (buying when paper dumps below mid, selling when it lifts above), holds the trade for roughly 50-300 steps while scalping the bid and offer around it, and cuts losers within a few ticks.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.lookback = 30
        self.decay = 0.92
        self.min_hold = 50
        self.max_hold = 250
        self.cooldown = 0

        self.target = 0
        self.entry_step = -1
        self.entry_equity = 0.0
        self.trade_dir = 0

        self.last_pos = 0
        self.steps_since_change = 0
        self.osc_flag = 1

        self.ema_abs_p = 0.25
        self.vol_ema = None
        self.last_mid = None

    # ---------- helpers ----------
    def _pressure(self, obs, mid, half_spread):
        prices = obs.get("trade_prices") or []
        vols = obs.get("trade_volumes") or []
        n = min(len(prices), len(vols), self.lookback)
        if n == 0:
            return 0.0
        p = np.asarray(prices[-n:], dtype=float)
        v = np.abs(np.asarray(vols[-n:], dtype=float)) + 1.0
        w = self.decay ** np.arange(n - 1, -1, -1)
        scale = max(half_spread, self.tick)
        x = np.tanh((p - mid) / scale)
        tw = w * v
        s = float(np.sum(tw))
        if s <= 0:
            return 0.0
        return float(np.sum(tw * x) / s)

    def _ref_band(self, obs, mid):
        prices = obs.get("trade_prices") or []
        if len(prices) > 0:
            ref = float(np.mean(prices))
        else:
            ref = mid
        return ref * 0.955, ref * 1.045

    def _clip_price(self, px, lo, hi):
        px = min(max(px, lo), hi)
        return round(round(px / self.tick) * self.tick, 2)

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
        mid = obs.get("mid")
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        if best_bid is None or not np.isfinite(best_bid):
            best_bid = bids[0][0] if bids else None
        if best_ask is None or not np.isfinite(best_ask):
            best_ask = asks[0][0] if asks else None
        if mid is None or not np.isfinite(mid):
            if best_bid is not None and best_ask is not None:
                mid = 0.5 * (best_bid + best_ask)
            else:
                tp = obs.get("trade_prices") or []
                if not tp:
                    return []
                mid = float(tp[-1])
        mid = float(mid)
        if best_bid is None:
            best_bid = mid - self.tick
        if best_ask is None:
            best_ask = mid + self.tick
        best_bid = float(best_bid)
        best_ask = float(best_ask)
        spread = max(best_ask - best_bid, self.tick)
        half_spread = spread / 2.0

        # track activity
        if pos != self.last_pos:
            self.steps_since_change = 0
        else:
            self.steps_since_change += 1
        self.last_pos = pos

        # volatility of mid (per step)
        if self.last_mid is not None:
            dm = abs(mid - self.last_mid)
            self.vol_ema = dm if self.vol_ema is None else 0.97 * self.vol_ema + 0.03 * dm
        self.last_mid = mid
        vol = self.vol_ema if self.vol_ema is not None else self.tick

        # who is getting out: trades printing below mid = sellers dumping, above = buyers chasing
        p = self._pressure(obs, mid, half_spread)
        self.ema_abs_p = 0.98 * self.ema_abs_p + 0.02 * abs(p)
        thr = min(0.6, max(0.15, 1.1 * self.ema_abs_p))

        # "a few ticks" stop, widened slightly if the tape is wild
        stop_dist = max(4 * self.tick, 1.5 * spread, 4.0 * vol)
        take_dist = 2.5 * stop_dist

        equity = cash + pos * mid
        if self.cooldown > 0:
            self.cooldown -= 1

        # ---------- trade management ----------
        if self.trade_dir != 0:
            age = step - self.entry_step
            npos = max(abs(pos), 1)
            pnl_ps = (equity - self.entry_equity) / npos
            exit_now = False
            reverse = False
            if abs(pos) > 0 and pnl_ps < -stop_dist and age > 2:
                exit_now = True
                self.cooldown = 10
            elif age >= self.max_hold:
                exit_now = True
            elif age >= self.min_hold:
                # the other side is now panicking into us -> hand them our paper
                if self.trade_dir > 0 and p > thr:
                    exit_now, reverse = True, True
                elif self.trade_dir < 0 and p < -thr:
                    exit_now, reverse = True, True
                elif pnl_ps > take_dist:
                    exit_now = True
            if exit_now:
                if reverse and self.cooldown == 0:
                    self._enter(-self.trade_dir, abs(p), thr, step, equity)
                else:
                    self.target = 0
                    self.trade_dir = 0
        elif self.cooldown == 0 and abs(p) > thr and len(obs.get("trade_prices") or []) >= 5:
            # fade the panic: paper dumping below mid -> buy the bid; paper lifting above -> sell the offer
            self._enter(-1 if p > 0 else 1, abs(p), thr, step, equity)

        # ---------- order generation ----------
        lo, hi = self._ref_band(obs, mid)
        orders = []
        delta = self.target - pos
        urgent = (self.trade_dir == 0 and pos != 0 and self.target == 0 and self.cooldown > 0)

        if delta != 0:
            side = "buy" if delta > 0 else "sell"
            remaining = abs(delta)
            step_qty = min(remaining, 2 * self.max_qty)
            if urgent or self.steps_since_change >= 2:
                q = min(self.max_qty, step_qty)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                step_qty -= q
            if step_qty > 0:
                px = best_bid if side == "buy" else best_ask
                # lean in a tick inside if the spread allows
                if spread > 2 * self.tick:
                    px = px + self.tick if side == "buy" else px - self.tick
                px = self._clip_price(px, lo, hi)
                while step_qty > 0 and len(orders) < self.max_orders - 2:
                    q = min(self.max_qty, step_qty)
                    orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
                    step_qty -= q
        else:
            # at target: keep the pit honest - make sure we trade at least every few steps
            if self.steps_since_change >= 2:
                d = self.osc_flag
                if pos >= self.max_pos:
                    d = -1
                elif pos <= -self.max_pos:
                    d = 1
                orders.append({"side": "buy" if d > 0 else "sell", "type": "market", "qty": 1})
                self.osc_flag = -d

        # scalp around the core: buy the bid, sell the offer, small size
        scalp = 2 if self.trade_dir != 0 else 3
        bid_px = self._clip_price(best_bid, lo, hi)
        ask_px = self._clip_price(best_ask, lo, hi)
        if len(orders) < self.max_orders and pos + scalp <= self.max_pos and not (urgent and pos > 0):
            orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": scalp})
        if len(orders) < self.max_orders and pos - scalp >= -self.max_pos and not (urgent and pos < 0):
            orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": scalp})

        return orders[: self.max_orders]

    def _enter(self, direction, strength, thr, step, equity):
        frac = min(1.0, max(0.0, (strength - thr) / max(1e-6, 1.0 - thr)))
        size = int(round(35 + 50 * frac))
        size = min(size, self.max_pos - 5)
        self.target = direction * size
        self.trade_dir = direction
        self.entry_step = step
        self.entry_equity = equity
        self.max_hold = int(np.random.randint(150, 301))
