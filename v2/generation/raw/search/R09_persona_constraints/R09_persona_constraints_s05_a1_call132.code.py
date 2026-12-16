# Strategy: A home-built volatility-regime indicator stack that trades moving-average crossover breakouts when recent trade-price volatility expands and Bollinger-style overbought/oversold mean reversion when it contracts, sizes positions inversely to volatility, holds each directional bet for roughly 50-300 steps, and keeps actively rebalancing toward a dithered target.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # "tuned" parameters (my backtest says these work)
        self.fast_a = 2.0 / (8 + 1)
        self.slow_a = 2.0 / (34 + 1)
        self.bb_len = 40
        self.z_entry = 1.6
        self.z_overbought = 2.6
        self.min_hold = 50
        self.max_hold = 300
        self.warmup = 30

        self.mids = []
        self.ema_f = None
        self.ema_s = None
        self.vol_ref = None
        self.direction = 0
        self.strength = 0.0
        self.entry_step = 0
        self.entry_price = 0.0
        self.cooldown = 0

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _order(self, side, qty, obs, mid):
        qty = int(min(qty, self.max_qty))
        if qty <= 0:
            return None
        bb = obs.get("best_bid") or 0.0
        ba = obs.get("best_ask") or 0.0
        if side == "buy":
            px = ba if (ba and ba > 0 and math.isfinite(ba)) else mid + self.tick
            px = min(px, mid * 1.02)
        else:
            px = bb if (bb and bb > 0 and math.isfinite(bb)) else mid - self.tick
            px = max(px, mid * 0.98)
        px = self._round(px)
        if px <= 0:
            return None
        return {"side": side, "type": "limit", "price": px, "qty": qty}

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        step = int(obs.get("step", 0))
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))
        if mid is None or not math.isfinite(mid) or mid <= 0:
            bb = obs.get("best_bid") or 0.0
            ba = obs.get("best_ask") or 0.0
            if bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            else:
                tp = obs.get("trade_prices") or []
                if not tp:
                    return []
                mid = float(tp[-1])
        mid = float(mid)

        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]

        # EMAs (moving average crossover)
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        else:
            self.ema_f += self.fast_a * (mid - self.ema_f)
            self.ema_s += self.slow_a * (mid - self.ema_s)

        # Volatility and dispersion of recent trade prices
        tp = np.asarray(obs.get("trade_prices") or [], dtype=float)
        tp = tp[np.isfinite(tp) & (tp > 0)] if tp.size else tp
        if tp.size >= 6:
            lr = np.diff(np.log(tp))
            vol_s = float(np.std(lr[-20:])) if lr.size >= 2 else 0.0
            disp = float(np.std(tp))
        else:
            m = np.asarray(self.mids[-30:], dtype=float)
            lr = np.diff(np.log(m)) if m.size >= 3 else np.array([0.0])
            vol_s = float(np.std(lr))
            disp = float(np.std(m)) if m.size >= 2 else 0.0
        vol_s = max(vol_s, 1e-6)
        if self.vol_ref is None:
            self.vol_ref = vol_s
        else:
            self.vol_ref += 0.01 * (vol_s - self.vol_ref)
        regime = vol_s / max(self.vol_ref, 1e-9)

        # Bollinger z-score on mids (overbought / oversold)
        w = np.asarray(self.mids[-self.bb_len:], dtype=float)
        sd = float(np.std(w)) if w.size >= 5 else 0.0
        sd = max(sd, disp * 0.5, self.tick)
        z = (mid - float(np.mean(w))) / sd

        cross = self.ema_f - self.ema_s
        cross_sig = 1 if cross > 0 else (-1 if cross < 0 else 0)

        # Combine indicators, gated by volatility regime
        if regime > 1.1:
            # vol expansion: ride the crossover unless stretched too far
            sig = cross_sig
            strength = min(1.0, 0.6 + 0.4 * (regime - 1.1))
            if sig > 0 and z > self.z_overbought:
                sig, strength = 0, 0.0
            elif sig < 0 and z < -self.z_overbought:
                sig, strength = 0, 0.0
        else:
            # vol contraction: fade overbought / oversold
            if z > self.z_entry:
                sig, strength = -1, min(1.0, 0.5 + 0.2 * (z - self.z_entry))
            elif z < -self.z_entry:
                sig, strength = 1, min(1.0, 0.5 + 0.2 * (-z - self.z_entry))
            else:
                sig, strength = cross_sig, 0.4

        # Direction management with 50-300 step holding window
        if step >= self.warmup:
            if self.cooldown > 0:
                self.cooldown -= 1
            held = step - self.entry_step
            if self.direction == 0:
                if sig != 0 and self.cooldown == 0:
                    self.direction = sig
                    self.strength = strength
                    self.entry_step = step
                    self.entry_price = mid
            else:
                adverse = (self.entry_price - mid) * self.direction
                stop = max(4.0 * disp, 6.0 * vol_s * mid * math.sqrt(max(held, 1)) * 0.3)
                if held >= self.max_hold:
                    self.direction = 0
                    self.cooldown = 3
                elif held >= self.min_hold and adverse > stop:
                    self.direction = 0
                    self.cooldown = 5
                elif held >= self.min_hold and sig == -self.direction:
                    self.direction = sig
                    self.strength = strength
                    self.entry_step = step
                    self.entry_price = mid
                else:
                    # refresh conviction smoothly while holding
                    if sig == self.direction:
                        self.strength += 0.1 * (strength - self.strength)

        # Volatility-scaled target
        vol_scale = min(1.0, max(0.3, self.vol_ref / vol_s))
        mag = self.max_pos * 0.7 * vol_scale * max(0.3, self.strength)
        target = int(round(self.direction * mag))

        # Dither around target so the book keeps getting worked
        phase = step % 8
        dither = (0, 2, 2, 0, 0, -2, -2, 0)[phase]
        if self.direction == 0:
            dither = (0, 1, 1, 0, 0, -1, -1, 0)[phase]
        target += dither
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        if diff == 0:
            return []
        side = "buy" if diff > 0 else "sell"
        qty = abs(diff)
        if side == "buy":
            qty = min(qty, self.max_pos - pos)
        else:
            qty = min(qty, self.max_pos + pos)
        o = self._order(side, qty, obs, mid)
        return [o] if o else []
