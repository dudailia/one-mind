import math
import numpy as np


class Strategy:
    """
    1987 floor premium seller, translated to a single-stock book.

    I get paid to be the house, right up until the house burns.

    - Quote both sides around a slow fair value. When price runs above
      fair I'm short, when it sags below I'm long. That's selling the
      rallies and buying the dips.
    - Charge for the wobble: quote width scales with realized volatility,
      because people pay up to trade with someone who's always there.
    - Inventory is delta. Skew quotes against it, and hedge with market
      orders once it gets fat.
    - When moves get unusually large relative to normal, the house is on
      fire. Cut everything to flat, stop quoting, and wait for things to
      calm down before writing paper again.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # fair value and volatility state
        self.fair = None
        self.last_mid = None
        self.fast_vol = None   # short-horizon abs move EWMA
        self.slow_vol = None   # baseline abs move EWMA
        self.fair_alpha = 0.03
        self.fast_alpha = 0.25
        self.slow_alpha = 0.01

        # risk regime
        self.cooldown = 0
        self.cooldown_len = 25
        self.panic_ratio = 3.0      # fast vol vs baseline
        self.gap_mult = 6.0         # single-step jump vs baseline
        self.stretch_mult = 12.0    # distance from fair vs baseline

        # quoting
        self.soft_limit = int(0.6 * self.max_pos)   # start hedging past here
        self.warmup = 20

    # ---------- helpers ----------
    def _round_down(self, p):
        return math.floor(p / self.tick + 1e-9) * self.tick

    def _round_up(self, p):
        return math.ceil(p / self.tick - 1e-9) * self.tick

    @staticmethod
    def _ok(x):
        try:
            return x is not None and math.isfinite(float(x)) and float(x) > 0
        except Exception:
            return False

    def _flatten(self, pos, orders):
        remaining = abs(pos)
        side = "sell" if pos > 0 else "buy"
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        return orders

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        orders = []
        pos = int(obs.get("position", 0))
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")

        if not self._ok(mid):
            if self._ok(bb) and self._ok(ba):
                mid = 0.5 * (float(bb) + float(ba))
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        mid = float(mid)

        # ---- update state ----
        if self.fair is None:
            self.fair = mid
            self.last_mid = mid
            self.fast_vol = self.tick
            self.slow_vol = self.tick
            return []

        move = abs(mid - self.last_mid)
        self.last_mid = mid
        self.fast_vol = (1 - self.fast_alpha) * self.fast_vol + self.fast_alpha * move
        self.slow_vol = (1 - self.slow_alpha) * self.slow_vol + self.slow_alpha * move
        base_vol = max(self.slow_vol, self.tick * 0.5)

        # fair value: slow EMA, nudged by recent trade VWAP
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        anchor = mid
        if len(tp) >= 5 and len(tp) == len(tv):
            p = np.asarray(tp[-20:], dtype=float)
            v = np.abs(np.asarray(tv[-20:], dtype=float))
            if v.sum() > 0 and np.all(np.isfinite(p)):
                anchor = 0.7 * mid + 0.3 * float((p * v).sum() / v.sum())
        self.fair = (1 - self.fair_alpha) * self.fair + self.fair_alpha * anchor

        step = int(obs.get("step", 0))
        if step < self.warmup:
            return []

        # ---- is the house on fire? ----
        stretch = abs(mid - self.fair)
        burning = (
            self.fast_vol > self.panic_ratio * base_vol
            or move > self.gap_mult * base_vol
            or stretch > self.stretch_mult * base_vol
        )
        if burning:
            self.cooldown = self.cooldown_len
            # re-anchor fair so we don't fade a genuine regime change forever
            self.fair = 0.5 * self.fair + 0.5 * mid

        if self.cooldown > 0:
            self.cooldown -= 1
            if pos != 0:
                return self._flatten(pos, orders)
            return []

        if not (self._ok(bb) and self._ok(ba)) or float(ba) <= float(bb):
            # no proper book: just trim risk
            if abs(pos) > self.soft_limit:
                excess = abs(pos) - self.soft_limit
                return self._flatten(int(math.copysign(excess, pos)), orders)
            return []
        bb, ba = float(bb), float(ba)

        # ---- delta hedge when inventory gets fat ----
        if abs(pos) > self.soft_limit:
            hedge = min(self.max_qty, abs(pos) - self.soft_limit)
            orders.append({"side": "sell" if pos > 0 else "buy",
                           "type": "market", "qty": int(hedge)})
            pos_after = pos - hedge if pos > 0 else pos + hedge
        else:
            pos_after = pos

        # ---- write premium: quote around fair ----
        inv = pos_after / float(self.max_pos)              # -1..1
        half = max(1.5 * self.tick, 1.2 * base_vol, 0.5 * (ba - bb))
        # widen modestly when vol is elevated but not panicky
        vol_ratio = self.fast_vol / base_vol
        if vol_ratio > 1.5:
            half *= min(2.0, vol_ratio / 1.5)
        skew = inv * 2.0 * half                              # lean against inventory

        bid_px = self._round_down(self.fair - half - skew)
        ask_px = self._round_up(self.fair + half - skew)

        # never cross; at best, improve the inside by a tick or join
        bid_px = min(bid_px, ba - self.tick)
        ask_px = max(ask_px, bb + self.tick)
        if ask_px - bid_px < self.tick:
            ask_px = bid_px + self.tick
        bid_px = round(bid_px, 2)
        ask_px = round(ask_px, 2)

        # size: smaller on the side that adds to inventory
        base_q = self.max_qty
        buy_room = max(0, self.max_pos - pos_after)
        sell_room = max(0, self.max_pos + pos_after)
        buy_q = int(max(0, min(buy_room, round(base_q * (1 - max(0.0, inv))))))
        sell_q = int(max(0, min(sell_room, round(base_q * (1 + min(0.0, inv))))))

        if buy_q > 0 and bid_px > 0 and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit",
                           "price": bid_px, "qty": buy_q})
        if sell_q > 0 and ask_px > 0 and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit",
                           "price": ask_px, "qty": sell_q})

        # second layer further out: catch the overreactions
        outer = 2.5 * half
        bid2 = round(self._round_down(self.fair - outer - skew), 2)
        ask2 = round(self._round_up(self.fair + outer - skew), 2)
        bid2 = min(bid2, round(bid_px - self.tick, 2))
        ask2 = max(ask2, round(ask_px + self.tick, 2))
        buy2 = int(min(max(0, buy_room - buy_q), self.max_qty // 2))
        sell2 = int(min(max(0, sell_room - sell_q), self.max_qty // 2))
        if buy2 > 0 and bid2 > 0 and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit",
                           "price": bid2, "qty": buy2})
        if sell2 > 0 and ask2 > 0 and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit",
                           "price": ask2, "qty": sell2})

        return orders
