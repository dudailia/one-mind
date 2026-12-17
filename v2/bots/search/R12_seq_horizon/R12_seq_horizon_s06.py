# Strategy: Short-horizon book-pressure momentum trader that follows level-1/2 queue imbalance and Cont-style order-flow-imbalance (quote-event) bursts, entering in the direction of book pressure and exiting within about 1-10 steps via time stop, pressure reversal, or tick-based profit/stop limits.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_bid = None
        self.prev_ask = None
        self.prev_bq = None
        self.prev_aq = None

        self.ofi_hist = []      # raw OFI values
        self.ofi_abs = []       # abs OFI for normalization
        self.sig_abs = []       # abs combined signal for adaptive threshold

        self.last_pos = 0
        self.entry_step = None
        self.entry_price = None
        self.direction = 0
        self.target = 0
        self.idle = 0
        self.hold_max = 8

    # ---------- helpers ----------
    def _push(self, lst, v, cap):
        lst.append(v)
        if len(lst) > cap:
            del lst[0]

    def _order(self, side, qty, typ, price=None):
        o = {"side": side, "type": typ, "qty": int(qty)}
        if typ == "limit":
            o["price"] = round(float(price), 2)
        return o

    def _trade_to(self, pos, target, obs, aggressive):
        orders = []
        diff = int(target - pos)
        if diff == 0:
            return orders
        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)
        spread = obs.get("spread", self.tick)
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        use_market = aggressive or spread <= 2.5 * self.tick or best_bid is None or best_ask is None
        n = 0
        while remaining > 0 and n < self.max_orders:
            q = min(self.max_qty, remaining)
            if use_market:
                orders.append(self._order(side, q, "market"))
            else:
                px = best_ask if side == "buy" else best_bid
                orders.append(self._order(side, q, "limit", px))
            remaining -= q
            n += 1
        return orders

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        mid = float(obs.get("mid", 0.0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        if not bids or not asks or mid <= 0:
            self.last_pos = pos
            return []

        bid, bq = float(bids[0][0]), float(bids[0][1])
        ask, aq = float(asks[0][0]), float(asks[0][1])
        spread = max(ask - bid, self.tick)

        # ---- position bookkeeping (entry tracking) ----
        if pos != self.last_pos:
            if self.last_pos == 0 or (pos != 0 and np.sign(pos) != np.sign(self.last_pos)):
                self.entry_step = step
                self.entry_price = mid
                self.direction = int(np.sign(pos))
            elif abs(pos) > abs(self.last_pos) and self.entry_price is not None:
                add = abs(pos) - abs(self.last_pos)
                self.entry_price = (self.entry_price * abs(self.last_pos) + mid * add) / abs(pos)
            if pos == 0:
                self.entry_step = None
                self.entry_price = None
                self.direction = 0
        self.last_pos = pos

        # ---- level-1/2 queue imbalance ----
        bq2 = float(bids[1][1]) if len(bids) > 1 else 0.0
        aq2 = float(asks[1][1]) if len(asks) > 1 else 0.0
        wb = bq + 0.5 * bq2
        wa = aq + 0.5 * aq2
        imb = (wb - wa) / (wb + wa) if (wb + wa) > 0 else 0.0

        # microprice offset in half-spread units
        micro = (bid * aq + ask * bq) / (bq + aq) if (bq + aq) > 0 else mid
        micro_off = (micro - mid) / (0.5 * spread)

        # ---- Cont-style order flow imbalance from quote changes ----
        ofi = 0.0
        if self.prev_bid is not None:
            if bid > self.prev_bid + 1e-9:
                e_b = bq
            elif bid < self.prev_bid - 1e-9:
                e_b = -self.prev_bq
            else:
                e_b = bq - self.prev_bq
            if ask < self.prev_ask - 1e-9:
                e_a = aq
            elif ask > self.prev_ask + 1e-9:
                e_a = -self.prev_aq
            else:
                e_a = aq - self.prev_aq
            ofi = e_b - e_a
        self.prev_bid, self.prev_ask, self.prev_bq, self.prev_aq = bid, ask, bq, aq

        self._push(self.ofi_hist, ofi, 10)
        self._push(self.ofi_abs, abs(ofi), 200)
        norm = np.mean(self.ofi_abs) if len(self.ofi_abs) >= 5 else max(abs(ofi), 1.0)
        norm = max(norm, 1e-6)
        recent = self.ofi_hist[-3:]
        ofi_s = (0.5 * recent[-1] + 0.3 * (recent[-2] if len(recent) > 1 else 0.0)
                 + 0.2 * (recent[-3] if len(recent) > 2 else 0.0)) / norm
        ofi_s = max(-3.0, min(3.0, ofi_s))

        s = 0.45 * imb + 0.20 * micro_off + 0.35 * (ofi_s / 1.5)
        self._push(self.sig_abs, abs(s), 300)

        if len(self.sig_abs) >= 30:
            thr = float(np.percentile(self.sig_abs, 62))
        else:
            thr = 0.25
        thr = max(thr, 0.05)
        if pos == 0 and self.idle > 2:
            thr *= max(0.4, 0.85 ** (self.idle - 2))

        orders = []
        if pos == 0:
            self.target = 0
            if abs(s) > thr:
                d = 1 if s > 0 else -1
                strength = min(1.0, (abs(s) - thr) / thr)
                size = int(10 + 20 * strength)
                size = min(size, self.max_pos)
                self.target = d * size
                self.hold_max = int(3 + round(7 * (1.0 - strength * 0.6)))
                self.hold_max = max(2, min(10, self.hold_max))
                # enter with first clip now, scale over next steps
                first = d * min(self.max_qty, size)
                orders = self._trade_to(0, first, obs, aggressive=False)
                self.idle = 0
            else:
                self.idle += 1
            return orders

        # ---- holding a position ----
        self.idle = 0
        d = int(np.sign(pos))
        age = step - self.entry_step if self.entry_step is not None else 0
        pnl_ticks = 0.0
        if self.entry_price is not None:
            pnl_ticks = d * (mid - self.entry_price) / self.tick
        spread_ticks = spread / self.tick
        stop = max(3.0, 1.5 * spread_ticks)
        take = max(4.0, 2.0 * spread_ticks)
        aligned = s * d

        exit_all = (
            age >= self.hold_max
            or aligned < -0.5 * thr
            or pnl_ticks <= -stop
            or pnl_ticks >= take
        )
        if exit_all:
            self.target = 0
            return self._trade_to(pos, 0, obs, aggressive=True)

        # scale in while pressure persists early in the trade
        if age <= 3 and aligned > thr and abs(pos) < abs(self.target):
            nxt = d * min(abs(self.target), abs(pos) + self.max_qty)
            return self._trade_to(pos, nxt, obs, aggressive=False)

        # pressure fading: peel off a clip
        if aligned < 0.4 * thr and age >= 1:
            nxt = d * max(0, abs(pos) - self.max_qty)
            return self._trade_to(pos, nxt, obs, aggressive=True)

        # pressure strengthening further: add modestly within limit
        if aligned > 1.8 * thr and abs(pos) < min(self.max_pos, 40) and age <= 5:
            nxt = d * min(40, abs(pos) + 5)
            return self._trade_to(pos, nxt, obs, aggressive=False)

        return []
