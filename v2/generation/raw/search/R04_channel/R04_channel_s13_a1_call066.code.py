# Strategy: Fits a linear trend line to the last ~400 stored mid prices, trades toward that line when the smoothed price strays from it (with a mild tilt in the trend's direction), and makes small dither trades so the position changes at least every other step.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.hist = []
        self.max_hist = 1000
        self.long_win = 400
        self.ema = None
        self.alpha = 2.0 / (15.0 + 1.0)
        self.last_pos = 0
        self.idle = 0
        self.dither_sign = 1
        self.spreads = []

    # ---------- helpers ----------
    def _round_tick(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _band(self):
        n = len(self.hist)
        if n == 0:
            return None, None
        ref = float(np.mean(self.hist[-300:]))
        return ref * 0.955, ref * 1.045

    def _marketable_price(self, side, qty, obs):
        levels = obs.get("asks") if side == "buy" else obs.get("bids")
        if not levels:
            return None
        cum = 0
        price = None
        for lv in levels:
            try:
                p, q = float(lv[0]), float(lv[1])
            except Exception:
                continue
            price = p
            cum += q
            if cum >= qty:
                break
        if price is None:
            return None
        lo, hi = self._band()
        if lo is not None:
            if side == "buy" and price > hi:
                price = math.floor(hi / self.tick) * self.tick
            if side == "sell" and price < lo:
                price = math.ceil(lo / self.tick) * self.tick
        return self._round_tick(price)

    def _signal(self):
        n = len(self.hist)
        if n < 30:
            return 0.0
        L = min(n, self.long_win)
        y = np.asarray(self.hist[-L:], dtype=float)
        x = np.arange(L, dtype=float)
        xm = x.mean()
        ym = y.mean()
        dx = x - xm
        sxx = float(np.dot(dx, dx))
        slope = float(np.dot(dx, y - ym)) / sxx if sxx > 0 else 0.0
        fitted = ym + slope * dx
        resid = y - fitted
        sig = float(np.std(resid))
        sig = max(sig, 2.0 * self.tick, 1e-9)
        fitted_end = ym + slope * (L - 1 - xm)
        r = self.ema - fitted_end
        z = r / sig
        rev = -math.tanh(z / 1.5)
        drift_ratio = slope * L / (4.0 * sig)
        tr = math.tanh(drift_ratio)
        conf = min(1.0, (n - 30) / 200.0 + 0.15)
        s = conf * (0.85 * rev + 0.35 * tr)
        return max(-1.0, min(1.0, s))

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = obs.get("mid")
        try:
            mid = float(mid)
        except Exception:
            mid = float("nan")
        if not (mid > 0 and math.isfinite(mid)):
            tp = obs.get("trade_prices") or []
            if tp:
                mid = float(tp[-1])
            elif self.hist:
                mid = self.hist[-1]
            else:
                return []

        self.hist.append(mid)
        if len(self.hist) > self.max_hist:
            del self.hist[: len(self.hist) - self.max_hist]
        self.ema = mid if self.ema is None else self.ema + self.alpha * (mid - self.ema)

        pos = int(obs.get("position", 0))
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # spread monitoring for risk control
        spread = obs.get("spread")
        try:
            spread = float(spread)
        except Exception:
            spread = float("nan")
        wide = False
        if math.isfinite(spread) and spread > 0:
            self.spreads.append(spread)
            if len(self.spreads) > 200:
                del self.spreads[:-200]
            if len(self.spreads) >= 20:
                med = float(np.median(self.spreads))
                if med > 0 and spread > 4.0 * med:
                    wide = True

        sig = self._signal()
        target = int(round(sig * self.max_pos))
        target = max(-self.max_pos, min(self.max_pos, target))
        delta = target - pos

        side = None
        qty = 0
        if abs(delta) >= 2:
            side = "buy" if delta > 0 else "sell"
            qty = min(abs(delta), self.max_qty)
            if wide:
                qty = min(qty, 3)
        elif self.idle >= 1:
            qty = 2
            if delta != 0:
                side = "buy" if delta > 0 else "sell"
            else:
                side = "buy" if self.dither_sign > 0 else "sell"
                self.dither_sign = -self.dither_sign
            if side == "buy" and pos + qty > self.max_pos:
                side = "sell"
            elif side == "sell" and pos - qty < -self.max_pos:
                side = "buy"

        if side is None or qty <= 0:
            return []

        # respect position limit ourselves
        if side == "buy":
            qty = min(qty, self.max_pos - pos)
        else:
            qty = min(qty, self.max_pos + pos)
        if qty <= 0:
            return []

        price = self._marketable_price(side, qty, obs)
        if price is None or not (price > 0):
            return [{"side": side, "type": "market", "qty": int(qty)}]
        return [{"side": side, "type": "limit", "price": float(price), "qty": int(qty)}]
