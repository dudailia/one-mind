import math
import numpy as np


class Strategy:
    """
    The floor man. Sell the premium, be the house, hedge the delta.
    Prices wobble around fair; people pay up for protection on the rallies and
    dump on the dips. Lean against both. But the second the tape moves bigger
    than the range says it should, get flat and step out of the pit.
    "I get paid to be the house, right up until the house burns."
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # fair value / range state
        self.fair = None
        self.prev_mid = None
        self.fast_vol = None      # recent step-move size
        self.slow_vol = None      # "normal" step-move size (the range we sell)
        self.dev_var = None       # variance of mid around fair (width of the range)

        self.fair_alpha = 0.04
        self.fast_alpha = 0.25
        self.slow_alpha = 0.01
        self.dev_alpha = 0.03

        # panic machinery
        self.cooldown = 0
        self.cooldown_len = 25
        self.shock_mult = 5.0      # single-step move vs normal = gap
        self.vol_ratio_cut = 2.5   # fast vol vs slow vol = market's on fire
        self.z_cut = 3.5           # too far out of the range = not a wobble anymore

        # inventory / hedge
        self.soft_limit = int(0.6 * self.max_pos)   # beyond this, hedge by crossing
        self.skew_per_share = 0.0                   # set from vol each tick

        # bad-month memory
        self.peak_equity = None
        self.size_mult = 1.0
        self.warmup = 20
        self.n = 0

    # ------------------------------------------------------------------ utils
    def _round_down(self, p):
        return math.floor(p / self.tick + 1e-9) * self.tick

    def _round_up(self, p):
        return math.ceil(p / self.tick - 1e-9) * self.tick

    def _flatten(self, position, orders, aggressive_all=True):
        remaining = abs(position)
        side = "sell" if position > 0 else "buy"
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
            if not aggressive_all:
                break
        return orders

    # --------------------------------------------------------------- on_tick
    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            mid = float(obs.get("mid", 0.0) or 0.0)
            best_bid = float(obs.get("best_bid", 0.0) or 0.0)
            best_ask = float(obs.get("best_ask", 0.0) or 0.0)
            position = int(obs.get("position", 0) or 0)
            cash = float(obs.get("cash", 0.0) or 0.0)
            tp = obs.get("trade_prices") or []
            tv = obs.get("trade_volumes") or []

            if not (mid > 0) or not np.isfinite(mid):
                if best_bid > 0 and best_ask > 0:
                    mid = 0.5 * (best_bid + best_ask)
                else:
                    return self._flatten(position, []) if position != 0 else []
            if best_bid <= 0 or best_ask <= 0 or best_ask <= best_bid:
                best_bid = mid - self.tick
                best_ask = mid + self.tick
            spread = best_ask - best_bid

            self.n += 1

            # ---- fair value: slow EMA of mid blended with recent trade VWAP
            vwap = None
            if len(tp) > 0 and len(tv) == len(tp):
                p = np.asarray(tp[-30:], dtype=float)
                v = np.abs(np.asarray(tv[-30:], dtype=float))
                if v.sum() > 0:
                    vwap = float((p * v).sum() / v.sum())

            if self.fair is None:
                self.fair = mid
                self.prev_mid = mid
                self.fast_vol = max(self.tick, 0.5 * spread)
                self.slow_vol = self.fast_vol
                self.dev_var = (2 * self.tick) ** 2
                self.peak_equity = cash + position * mid

            move = mid - self.prev_mid
            amove = abs(move)
            self.prev_mid = mid

            # shock test uses the vol BEFORE this move updates it
            normal_vol = max(self.slow_vol, 0.5 * self.tick)
            gap = self.n > self.warmup and amove > self.shock_mult * normal_vol and amove > 3 * self.tick

            self.fast_vol += self.fast_alpha * (amove - self.fast_vol)
            if not gap:  # don't let a gap redefine "normal" too quickly
                self.slow_vol += self.slow_alpha * (amove - self.slow_vol)

            anchor = mid if vwap is None else 0.7 * mid + 0.3 * vwap
            self.fair += self.fair_alpha * (anchor - self.fair)
            dev = mid - self.fair
            self.dev_var += self.dev_alpha * (dev * dev - self.dev_var)
            dev_sd = max(math.sqrt(max(self.dev_var, 0.0)), self.tick)
            z = dev / dev_sd

            # ---- bad-month memory: drawdown shrinks the book, permanently-ish
            equity = cash + position * mid
            if equity > self.peak_equity:
                self.peak_equity = equity
                self.size_mult = min(1.0, self.size_mult + 0.002)
            dd = self.peak_equity - equity
            dd_unit = 0.02 * mid * self.max_pos
            if dd > dd_unit:
                self.size_mult = max(0.3, self.size_mult * 0.97)

            # ---- warmup: watch the pit, don't trade
            if self.n <= self.warmup:
                return []

            # ---- the house burns: unusual move -> cut everything, step back
            vol_ratio = self.fast_vol / max(self.slow_vol, 1e-9)
            fire = gap or vol_ratio > self.vol_ratio_cut or abs(z) > self.z_cut
            if fire:
                self.cooldown = self.cooldown_len
            if self.cooldown > 0:
                self.cooldown -= 1
                if position != 0:
                    self._flatten(position, orders)
                return orders

            # ---- delta hedge: inventory beyond soft limit gets laid off now
            if abs(position) > self.soft_limit:
                excess = abs(position) - self.soft_limit
                side = "sell" if position > 0 else "buy"
                q = min(self.max_qty, excess)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                position += -q if position > 0 else q

            # ---- quoting: be the house around fair, lean against the wobble
            vol = max(self.slow_vol, self.tick)
            half_edge = max(self.tick, 0.5 * spread, 0.8 * vol)
            # inventory skew: full position shifts reservation by ~2 edges
            self.skew_per_share = 2.0 * half_edge / max(self.max_pos, 1)
            reservation = self.fair - position * self.skew_per_share

            bid_px = self._round_down(reservation - half_edge)
            ask_px = self._round_up(reservation + half_edge)
            # stay passive: we are the house, the customer crosses to us
            bid_px = min(bid_px, self._round_down(best_ask - self.tick))
            ask_px = max(ask_px, self._round_up(best_bid + self.tick))
            if ask_px <= bid_px:
                ask_px = bid_px + self.tick

            # size: lean harder into fading the further price is from fair
            base = max(1, int(round(self.max_qty * self.size_mult)))
            lean = max(-1.0, min(1.0, z / 2.0))
            buy_base = base * (1.0 - 0.7 * lean)   # below fair -> buy more
            sell_base = base * (1.0 + 0.7 * lean)  # above fair -> sell more

            room_long = self.max_pos - position
            room_short = self.max_pos + position
            inv_frac = position / max(self.max_pos, 1)
            buy_base *= max(0.0, 1.0 - max(0.0, inv_frac))
            sell_base *= max(0.0, 1.0 + min(0.0, inv_frac))

            levels = 2
            slots = self.max_orders - len(orders)
            per_side = max(0, min(levels, slots // 2))
            step_px = max(self.tick, self._round_up(0.5 * vol))

            for i in range(per_side):
                frac = 1.0 if i == 0 else 0.6
                bq = int(min(self.max_qty, round(buy_base * frac), room_long))
                if bq > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(bid_px - i * step_px, 2), "qty": bq})
                    room_long -= bq
                sq = int(min(self.max_qty, round(sell_base * frac), room_short))
                if sq > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(ask_px + i * step_px, 2), "qty": sq})
                    room_short -= sq

            return orders[: self.max_orders]
        except Exception:
            return []
