# Strategy: Holds a slow EMA-trend directional view whose position size scales inversely with short-term EWMA volatility relative to long-run volatility, rebalancing toward that target each step with passive touch quotes, market orders when far from target, and small nudges so the position never sits idle.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Slow directional view: EMA crossover spans
        self.fast_span = 60
        self.slow_span = 240
        self.a_fast = 2.0 / (self.fast_span + 1.0)
        self.a_slow = 2.0 / (self.slow_span + 1.0)

        # Volatility estimators (EWMA of squared log returns)
        self.lam_short = 0.5 ** (1.0 / 40.0)   # half-life 40 steps
        self.lam_long = 0.5 ** (1.0 / 400.0)   # half-life 400 steps

        self.ema_f = None
        self.ema_s = None
        self.var_s = None
        self.var_l = None
        self.prev_mid = None
        self.n_ret = 0

        self.gross_scale = 0.8           # fraction of max_pos at full signal and normal vol
        self.vol_ratio_lo = 0.25
        self.vol_ratio_hi = 1.6
        self.signal_gain = 1.5
        self.urgent_gap = 15             # gap beyond which market orders are used
        self.idle_limit = 2              # max steps without a position change

        self.last_pos = 0
        self.last_change_step = 0
        self.dither_sign = 1

    def _clean_mid(self, obs):
        mid = obs.get("mid", None)
        try:
            mid = float(mid)
        except (TypeError, ValueError):
            mid = float("nan")
        if not (mid > 0 and math.isfinite(mid)):
            bb = obs.get("best_bid", None)
            ba = obs.get("best_ask", None)
            try:
                bb = float(bb)
                ba = float(ba)
                if bb > 0 and ba > 0 and math.isfinite(bb) and math.isfinite(ba):
                    mid = 0.5 * (bb + ba)
            except (TypeError, ValueError):
                pass
        if not (mid > 0 and math.isfinite(mid)):
            tp = obs.get("trade_prices", None) or []
            if len(tp) > 0:
                try:
                    mid = float(tp[-1])
                except (TypeError, ValueError):
                    mid = float("nan")
        if not (mid > 0 and math.isfinite(mid)):
            mid = self.prev_mid
        return mid

    def _update_state(self, mid):
        if self.prev_mid is not None and self.prev_mid > 0:
            r = math.log(mid / self.prev_mid)
            r2 = r * r
            if self.var_s is None:
                base = max(r2, 1e-8)
                self.var_s = base
                self.var_l = base
            else:
                self.var_s = self.lam_short * self.var_s + (1.0 - self.lam_short) * r2
                self.var_l = self.lam_long * self.var_l + (1.0 - self.lam_long) * r2
            self.n_ret += 1
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
        else:
            self.ema_f += self.a_fast * (mid - self.ema_f)
            self.ema_s += self.a_slow * (mid - self.ema_s)
        self.prev_mid = mid

    def _target(self):
        if self.n_ret < 30 or self.var_s is None:
            return 0
        vol_s = math.sqrt(max(self.var_s, 1e-12))
        vol_l = math.sqrt(max(self.var_l, 1e-12))
        trend = (self.ema_f - self.ema_s) / self.ema_s
        # Directional strength normalised by long-run vol over the fast horizon
        z = trend / (vol_l * math.sqrt(self.fast_span) + 1e-12)
        signal = math.tanh(self.signal_gain * z)
        # Inverse-volatility sizing relative to long-run vol
        ratio = vol_l / (vol_s + 1e-12)
        ratio = min(max(ratio, self.vol_ratio_lo), self.vol_ratio_hi)
        tgt = self.max_pos * self.gross_scale * signal * ratio
        tgt = int(round(tgt))
        return max(-self.max_pos, min(self.max_pos, tgt))

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))

        if pos != self.last_pos:
            self.last_change_step = step
            self.last_pos = pos

        mid = self._clean_mid(obs)
        if mid is None or not (mid > 0):
            return []
        self._update_state(mid)

        tick = self.tick
        try:
            bb = float(obs.get("best_bid"))
        except (TypeError, ValueError):
            bb = float("nan")
        try:
            ba = float(obs.get("best_ask"))
        except (TypeError, ValueError):
            ba = float("nan")
        if not (bb > 0 and math.isfinite(bb)):
            bb = mid - tick
        if not (ba > 0 and math.isfinite(ba)) or ba <= bb:
            ba = bb + tick
        spread = ba - bb

        target = self._target()
        orders = []
        proj = pos  # projected position if all orders fill

        def room_buy(p):
            return max(0, self.max_pos - p)

        def room_sell(p):
            return max(0, self.max_pos + p)

        diff = target - proj
        used_market = False

        # Urgent rebalancing with market orders when far from target
        if abs(diff) > self.urgent_gap:
            q = min(abs(diff) - self.urgent_gap // 2, self.max_qty)
            if diff > 0:
                q = min(q, room_buy(proj))
                if q > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
                    proj += q
                    used_market = True
            else:
                q = min(q, room_sell(proj))
                if q > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                    proj -= q
                    used_market = True

        # Idle guard: nudge with a small market order if position stagnates
        if not used_market and step - self.last_change_step >= self.idle_limit:
            d = target - proj
            if d != 0:
                side_sign = 1 if d > 0 else -1
                q = min(abs(d), 3)
            else:
                side_sign = self.dither_sign
                self.dither_sign = -self.dither_sign
                q = 1
            if side_sign > 0 and room_buy(proj) == 0:
                side_sign = -1
            if side_sign < 0 and room_sell(proj) == 0:
                side_sign = 1
            if side_sign > 0:
                q = min(q, room_buy(proj))
                if q > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
                    proj += q
            else:
                q = min(q, room_sell(proj))
                if q > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                    proj -= q

        # Passive limit orders at (or improving) the touch for the remaining gap
        diff = target - proj
        improve = spread > 2.5 * tick
        while diff != 0 and len(orders) < self.max_orders:
            if diff > 0:
                q = min(diff, self.max_qty, room_buy(proj))
                if q <= 0:
                    break
                px = bb + tick if improve else bb
                px = round(round(px / tick) * tick, 2)
                if px >= ba:
                    px = round(round(bb / tick) * tick, 2)
                orders.append({"side": "buy", "type": "limit", "price": float(px), "qty": int(q)})
                proj += q
            else:
                q = min(-diff, self.max_qty, room_sell(proj))
                if q <= 0:
                    break
                px = ba - tick if improve else ba
                px = round(round(px / tick) * tick, 2)
                if px <= bb:
                    px = round(round(ba / tick) * tick, 2)
                orders.append({"side": "sell", "type": "limit", "price": float(px), "qty": int(q)})
                proj -= q
            diff = target - proj
            if len(orders) >= 4:
                break

        return orders
