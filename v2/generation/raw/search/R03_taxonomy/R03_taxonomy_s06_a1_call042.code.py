# Strategy: Rests a volatility-scaled ladder of bids and asks several ticks behind the touch to catch temporary price dislocations, then exits each fill with a reversion-target limit order, and uses stops, time-outs and small market orders to keep inventory turning over.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_mid = None
        self.vol = None          # EWMA of |mid change|
        self.slow = None         # slow EWMA of mid, used as the "fair" reversion anchor
        self.ref = None          # very slow EWMA, approximates exchange reference price
        self.prev_pos = 0
        self.prev_cash = None
        self.avg_entry = None
        self.idle = 0            # steps since our position last changed
        self.hold = 0            # steps the current non-zero position has been held
        self.ladder_levels = 3
        self.ladder_sizes = [2, 3, 5]

    # ---------- helpers ----------
    def _floor_tick(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, 2)

    def _ceil_tick(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, 2)

    @staticmethod
    def _ok(x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    def _update_fills(self, pos, cash):
        dp = pos - self.prev_pos
        if dp != 0 and self.prev_cash is not None and self._ok(abs(cash - self.prev_cash) + 1e-12):
            fill_px = -(cash - self.prev_cash) / dp
            if not (math.isfinite(fill_px) and fill_px > 0):
                fill_px = self.prev_mid if self.prev_mid else None
            if fill_px is not None:
                if self.prev_pos == 0 or (self.prev_pos > 0) != (pos > 0) and pos != 0:
                    # opened fresh or flipped sides
                    self.avg_entry = fill_px
                    self.hold = 0
                elif abs(pos) > abs(self.prev_pos):
                    # added to position: blend
                    self.avg_entry = (self.avg_entry * abs(self.prev_pos) + fill_px * abs(dp)) / abs(pos) \
                        if self.avg_entry is not None else fill_px
                # reductions keep avg_entry unchanged
        if pos == 0:
            self.avg_entry = None
            self.hold = 0
        if dp != 0:
            self.idle = 0
        else:
            self.idle += 1
        if pos != 0:
            self.hold += 1

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")

        if not self._ok(mid):
            if self._ok(bb) and self._ok(ba):
                mid = 0.5 * (bb + ba)
            elif self.prev_mid is not None:
                mid = self.prev_mid
            else:
                self.prev_pos, self.prev_cash = pos, cash
                return []
        if not self._ok(bb):
            bb = mid - tick
        if not self._ok(ba):
            ba = mid + tick
        if ba <= bb:
            ba = bb + tick

        # --- state updates ---
        if self.prev_mid is None:
            self.prev_mid = mid
            self.vol = 2 * tick
            self.slow = mid
            self.ref = mid
        dm = abs(mid - self.prev_mid)
        self.vol = 0.94 * self.vol + 0.06 * dm
        vol = max(self.vol, tick)
        self.slow += (2.0 / 61.0) * (mid - self.slow)
        self.ref += (1.0 / 300.0) * (mid - self.ref)

        self._update_fills(pos, cash)

        lo_band = self.ref * 0.953
        hi_band = self.ref * 1.047

        orders = []
        buy_cap = self.max_pos - pos
        sell_cap = self.max_pos + pos

        def add(side, typ, qty, price=None):
            nonlocal buy_cap, sell_cap
            if len(orders) >= self.max_orders:
                return
            qty = int(min(qty, self.max_qty))
            cap = buy_cap if side == "buy" else sell_cap
            qty = min(qty, cap)
            if qty <= 0:
                return
            o = {"side": side, "type": typ, "qty": qty}
            if typ == "limit":
                price = min(max(price, lo_band), hi_band)
                price = self._floor_tick(price) if side == "buy" else self._ceil_tick(price)
                if price <= 0:
                    return
                o["price"] = price
            orders.append(o)
            if side == "buy":
                buy_cap -= qty
            else:
                sell_cap -= qty

        inv = pos / float(self.max_pos)
        deviation = (mid - self.slow) / vol  # z-like dislocation from the anchor

        # --- 1. risk exits: stop-loss / time-out via market order ---
        stop_hit = False
        if pos != 0 and self.avg_entry is not None:
            adverse = (self.avg_entry - mid) if pos > 0 else (mid - self.avg_entry)
            stop_dist = max(10 * vol, 12 * tick)
            if adverse > stop_dist or self.hold > 120 or abs(pos) >= 0.9 * self.max_pos and adverse > 0.5 * stop_dist:
                stop_hit = True
                q = min(abs(pos), self.max_qty)
                add("sell" if pos > 0 else "buy", "market", q)

        # --- 2. activity keeper: small market trade if idle ---
        if not stop_hit and self.idle >= 2:
            if pos != 0:
                q = min(abs(pos), 2 if abs(pos) < 30 else 4)
                add("sell" if pos > 0 else "buy", "market", q)
            else:
                # lean with the reversion signal
                side = "buy" if deviation < 0 else "sell"
                add(side, "market", 1)

        # --- 3. take-profit: harvest the reversion ---
        if pos != 0:
            q = min(abs(pos), self.max_qty)
            entry = self.avg_entry if self.avg_entry is not None else mid
            min_edge = max(2 * tick, 0.8 * vol)
            if pos > 0:
                target = max(entry + min_edge, min(self.slow, entry + 6 * vol))
                # urgency: shrink target as holding time / inventory grows
                urg = min(1.0, self.hold / 60.0 + abs(inv))
                target = target - urg * (target - (entry + tick))
                price = max(target, bb + tick) if target > bb else bb  # marketable if already reached
                add("sell", "limit", q, price)
            else:
                target = min(entry - min_edge, max(self.slow, entry - 6 * vol))
                urg = min(1.0, self.hold / 60.0 + abs(inv))
                target = target + urg * ((entry - tick) - target)
                price = min(target, ba - tick) if target < ba else ba
                add("buy", "limit", q, price)

        # --- 4. deep ladder on both sides ---
        base = max(3 * tick, 2.0 * vol)
        step = max(2 * tick, 1.5 * vol)
        skew = 4.0 * vol
        # when price is already dislocated below anchor, bring bids a bit closer (and asks further), and vice versa
        dislo_shift = np.clip(deviation, -3.0, 3.0) * 0.5 * vol

        buy_scale = max(0.0, 1.0 - max(inv, 0.0) * 1.2)
        sell_scale = max(0.0, 1.0 + min(inv, 0.0) * 1.2)

        for i in range(self.ladder_levels):
            depth = base + i * step
            bp = bb - depth - max(inv, 0.0) * skew + min(dislo_shift, 0.0)
            sp = ba + depth - min(inv, 0.0) * skew + max(dislo_shift, 0.0)
            bp = min(bp, bb - 2 * tick)
            sp = max(sp, ba + 2 * tick)
            size = self.ladder_sizes[i]
            bq = int(round(size * buy_scale))
            sq = int(round(size * sell_scale))
            if bq > 0:
                add("buy", "limit", bq, bp)
            if sq > 0:
                add("sell", "limit", sq, sp)

        self.prev_mid = mid
        self.prev_pos = pos
        self.prev_cash = cash
        return orders
