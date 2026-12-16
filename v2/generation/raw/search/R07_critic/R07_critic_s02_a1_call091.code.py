# Strategy: Regime-switching Bollinger/Donchian trader that fades price deviations from an adaptive EMA when the market is range-bound, flips to trend-following breakout positioning when a volatility-normalized trend is strong, and executes toward that target with inside-spread limit orders plus market orders for large gaps and to stay active.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.ema = None
        self.var = None
        self.ret_var = None
        self.last_mid = None
        self.last_pos = 0
        self.idle = 0
        self.alpha = 2.0 / (40 + 1)
        self.ralpha = 2.0 / (100 + 1)
        self.hist_cap = 400

    def _rnd(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _clip_qty(self, side, qty, pos):
        if side == "buy":
            room = self.max_pos - pos
        else:
            room = self.max_pos + pos
        return int(max(0, min(qty, self.max_qty, room)))

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")
        pos = int(obs.get("position", 0) or 0)
        valid_bb = bb is not None and isinstance(bb, (int, float)) and math.isfinite(bb) and bb > 0
        valid_ba = ba is not None and isinstance(ba, (int, float)) and math.isfinite(ba) and ba > 0
        if mid is None or not isinstance(mid, (int, float)) or not math.isfinite(mid) or mid <= 0:
            if valid_bb and valid_ba:
                mid = 0.5 * (bb + ba)
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        if not valid_bb:
            bb = mid - self.tick
        if not valid_ba:
            ba = mid + self.tick
        if ba <= bb:
            ba = bb + self.tick

        # --- state updates ---
        if self.ema is None:
            self.ema = mid
            self.var = (mid * 0.002) ** 2
            self.ret_var = (mid * 0.001) ** 2
        else:
            r = mid - self.last_mid
            self.ret_var = (1 - self.ralpha) * self.ret_var + self.ralpha * r * r
            dev = mid - self.ema
            self.ema += self.alpha * dev
            self.var = (1 - self.alpha) * self.var + self.alpha * dev * dev
        self.last_mid = mid
        self.mids.append(mid)
        if len(self.mids) > self.hist_cap:
            self.mids = self.mids[-self.hist_cap:]

        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        n = len(self.mids)
        sd = math.sqrt(max(self.var, 1e-12))
        sd = max(sd, self.tick)
        z = (mid - self.ema) / sd
        rsd = max(math.sqrt(max(self.ret_var, 1e-12)), self.tick * 0.25)

        # --- regime detection ---
        lb = 60
        trend_t = 0.0
        if n > lb:
            trend_t = (mid - self.mids[-lb - 1]) / (rsd * math.sqrt(lb))
        breakout = 0
        if n > 121:
            window = self.mids[-121:-1]
            hi = max(window)
            lo = min(window)
            if mid > hi:
                breakout = 1
            elif mid < lo:
                breakout = -1

        if n < 20:
            target = 0.0
        elif abs(trend_t) > 2.0 or (breakout != 0 and np.sign(trend_t) == breakout and abs(trend_t) > 1.3):
            strength = min(1.0, (abs(trend_t) - 1.0) / 2.0)
            strength = max(strength, 0.4)
            target = math.copysign(strength * self.max_pos * 0.9, trend_t if trend_t != 0 else breakout)
        else:
            frac = max(-1.0, min(1.0, z / 2.5))
            target = -frac * self.max_pos * 0.8
            if abs(z) < 0.3:
                target *= 0.5
        target = int(round(max(-self.max_pos, min(self.max_pos, target))))

        # --- price band estimate ---
        ref_window = self.mids[-300:]
        ref = float(np.mean(ref_window)) if ref_window else mid
        tps = obs.get("trade_prices") or []
        if len(tps) > 0 and n < 50:
            try:
                ref = float(np.mean(np.asarray(tps, dtype=float)))
            except Exception:
                pass
        band_lo = ref * 0.955
        band_hi = ref * 1.045

        orders = []
        diff = target - pos
        spread = ba - bb

        if abs(diff) >= 4:
            side = "buy" if diff > 0 else "sell"
            q = self._clip_qty(side, abs(diff), pos)
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": q})
                remaining = abs(diff) - q
                pos_after = pos + (q if side == "buy" else -q)
                if remaining > 0:
                    q2 = self._clip_qty(side, remaining, pos_after)
                    if q2 > 0:
                        px = bb if side == "buy" else ba
                        px = min(max(px, band_lo), band_hi)
                        orders.append({"side": side, "type": "limit", "price": self._rnd(px), "qty": q2})
        elif diff != 0:
            side = "buy" if diff > 0 else "sell"
            if self.idle >= 2:
                q = self._clip_qty(side, abs(diff), pos)
                if q > 0:
                    orders.append({"side": side, "type": "market", "qty": q})
            else:
                if side == "buy":
                    px = bb + self.tick if spread > 1.5 * self.tick else bb
                else:
                    px = ba - self.tick if spread > 1.5 * self.tick else ba
                px = min(max(px, band_lo), band_hi)
                q = self._clip_qty(side, abs(diff), pos)
                if q > 0:
                    orders.append({"side": side, "type": "limit", "price": self._rnd(px), "qty": q})
        else:
            # At target: quote a small two-sided pair around touch to keep turning over inventory.
            qb = self._clip_qty("buy", 2, pos)
            qs = self._clip_qty("sell", 2, pos)
            bpx = min(max(bb, band_lo), band_hi)
            apx = min(max(ba, band_lo), band_hi)
            if self.idle >= 2:
                # Force activity: small market nudge in the mean-reversion direction.
                side = "sell" if z > 0 else "buy"
                q = self._clip_qty(side, 2, pos)
                if q > 0:
                    orders.append({"side": side, "type": "market", "qty": q})
            else:
                if qb > 0:
                    orders.append({"side": "buy", "type": "limit", "price": self._rnd(bpx), "qty": qb})
                if qs > 0:
                    orders.append({"side": "sell", "type": "limit", "price": self._rnd(apx), "qty": qs})

        return orders[: self.max_orders]
