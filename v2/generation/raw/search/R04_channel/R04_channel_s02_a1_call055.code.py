# Strategy: A "win-stay, lose-shift" PnL-feedback trader that holds a directional position, adds to it while its mark-to-market PnL for the current episode rises, flips direction when that PnL draws down past a volatility-scaled stop, and shrinks size when overall session PnL falls from its peak.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.dir = 1 if np.random.rand() < 0.5 else -1
        self.prev_eq = None
        self.ema_d = 0.0
        self.sess_peak = None
        self.ep_start_step = 0
        self.ep_start_eq = 0.0
        self.ep_peak = 0.0
        self.last_pos = 0
        self.idle = 0
        self.last_mid = None

    # ---------- helpers ----------
    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _valid(self, x):
        try:
            return x is not None and math.isfinite(float(x)) and float(x) > 0
        except Exception:
            return False

    def _split(self, side, typ, price, qty, orders):
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_qty)
            o = {"side": side, "type": typ, "qty": int(q)}
            if typ == "limit":
                o["price"] = price
            orders.append(o)
            qty -= q

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            return []

    def _decide(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        trade_prices = list(obs.get("trade_prices", []) or [])
        trade_vols = list(obs.get("trade_volumes", []) or [])

        mid = obs.get("mid")
        if not self._valid(mid):
            if trade_prices and self._valid(trade_prices[-1]):
                mid = float(trade_prices[-1])
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        mid = float(mid)
        self.last_mid = mid

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        bb = float(bb) if self._valid(bb) else mid - self.tick
        ba = float(ba) if self._valid(ba) else mid + self.tick
        if ba <= bb:
            ba = bb + self.tick
        spread = ba - bb

        # ---- mark-to-market equity: the core driver ----
        eq = cash + pos * mid
        if self.prev_eq is None:
            self.prev_eq = eq
            self.sess_peak = eq
            self.ep_start_eq = eq
            self.ep_peak = eq
            self.ep_start_step = step
            if trade_vols:
                s = float(np.sum(trade_vols[-20:]))
                if s != 0:
                    self.dir = 1 if s > 0 else -1

        d = eq - self.prev_eq
        self.prev_eq = eq
        self.ema_d = 0.7 * self.ema_d + 0.3 * d
        self.sess_peak = max(self.sess_peak, eq)
        self.ep_peak = max(self.ep_peak, eq)

        # ---- volatility scale (supporting role: sizes the PnL stop) ----
        sigma = 0.0
        if len(trade_prices) >= 5:
            tp = np.asarray(trade_prices, dtype=float)
            tp = tp[np.isfinite(tp)]
            if len(tp) >= 5:
                sigma = float(np.std(np.diff(tp)))
        unit = max(3.0 * sigma, spread, 2 * self.tick, mid * 1e-4)

        hold = step - self.ep_start_step
        ep_gain = eq - self.ep_start_eq
        ep_dd = self.ep_peak - eq
        stop = unit * max(abs(pos), 10)

        # ---- win-stay / lose-shift on PnL ----
        flip = False
        if hold >= 3 and ep_dd > stop:
            flip = True
        elif hold >= 8 and ep_gain < 0 and self.ema_d < 0:
            flip = True
        elif hold >= 60 and ep_gain <= 0:
            flip = True
        if flip:
            self.dir = -self.dir
            self.ep_start_step = step
            self.ep_start_eq = eq
            self.ep_peak = eq
            ep_gain = 0.0

        # ---- size from PnL: pyramid on episode gains, shrink on session drawdown ----
        size = 30.0
        if ep_gain > 0:
            size += min(70.0, 5.0 * (ep_gain / unit) / 10.0 * 10.0 / 5.0 * 5.0 / 5.0)
        sess_dd = self.sess_peak - eq
        scale = 1.0 / (1.0 + sess_dd / (unit * 300.0))
        size = max(10.0, size * scale)
        size = min(size, float(self.max_pos))

        core = self.dir * int(round(size))
        # Small alternating inventory trim keeps position changing every other step.
        jitter = 4 if (step % 2 == 1) else 0
        target = core - self.dir * jitter
        target = int(max(-self.max_pos, min(self.max_pos, target)))

        diff = target - pos
        if diff == 0 and self.idle >= 1:
            diff = -self.dir * 2 if abs(pos) >= self.max_pos - 2 else self.dir * 2

        orders = []
        if diff != 0:
            side = "buy" if diff > 0 else "sell"
            qty = abs(diff)
            urgent = flip or qty >= 15
            aggr_qty = min(qty, 30) if urgent else qty
            if side == "buy":
                aggr_px = self._rp(ba + 2 * self.tick)
                pass_px = self._rp(bb)
            else:
                aggr_px = self._rp(bb - 2 * self.tick)
                pass_px = self._rp(ba)
            self._split(side, "limit", aggr_px, aggr_qty, orders)
            rest = qty - aggr_qty
            if rest > 0:
                self._split(side, "limit", pass_px, rest, orders)

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos
        return orders
