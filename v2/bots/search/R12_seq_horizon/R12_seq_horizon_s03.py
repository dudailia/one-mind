# Strategy: Medium-horizon channel-breakout trader that enters when mid breaks its 40-step range with confirmation from 5-level order-book depth imbalance, then sizes the position dynamically from open profit in volatility units, holding about 10-50 steps with a trailing stop, a hard stop and a time taper.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.sig = None          # EMA of absolute per-step mid change
        self.imb_ema = 0.0       # smoothed depth imbalance

        self.N = 40              # breakout channel length
        self.base = min(45, self.max_pos)
        self.min_hold = 10
        self.max_hold = 50

        self.dir = 0
        self.entry_step = 0
        self.entry_price = 0.0
        self.best_price = 0.0
        self.flat_since = 0
        self.cooldown = 0

    # ---------- helpers ----------
    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _valid(self, x):
        try:
            return x is not None and not math.isnan(float(x)) and float(x) > 0
        except Exception:
            return False

    def _depth_imbalance(self, obs):
        bq = 0.0
        aq = 0.0
        try:
            for lv in (obs.get("bids") or [])[:5]:
                bq += float(lv[1])
            for lv in (obs.get("asks") or [])[:5]:
                aq += float(lv[1])
        except Exception:
            return 0.0
        tot = bq + aq
        if tot <= 0:
            return 0.0
        return (bq - aq) / tot

    def _orders_toward(self, delta, obs, max_total):
        orders = []
        if delta == 0:
            return orders
        qty_left = min(abs(delta), max_total)
        side = "buy" if delta > 0 else "sell"
        best_ask = obs.get("best_ask")
        best_bid = obs.get("best_bid")
        if side == "buy":
            px = float(best_ask) if self._valid(best_ask) else None
        else:
            px = float(best_bid) if self._valid(best_bid) else None
        n = 0
        while qty_left > 0 and n < self.max_orders:
            q = min(qty_left, self.max_qty)
            if px is not None:
                orders.append({"side": side, "type": "limit", "price": self._rp(px), "qty": int(q)})
            else:
                orders.append({"side": side, "type": "market", "qty": int(q)})
            qty_left -= q
            n += 1
        return orders

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        mid = obs.get("mid")
        if not self._valid(mid):
            if not self.mids:
                return []
            mid = self.mids[-1]
        mid = float(mid)

        if self.mids:
            d = abs(mid - self.mids[-1])
            if self.sig is None:
                self.sig = max(d, self.tick)
            else:
                self.sig = 0.97 * self.sig + 0.03 * d
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]

        imb = self._depth_imbalance(obs)
        self.imb_ema = 0.8 * self.imb_ema + 0.2 * imb

        pos = int(obs.get("position", 0))

        if len(self.mids) < self.N + 2 or self.sig is None:
            return []

        sig = max(self.sig, 0.5 * self.tick)
        hv = sig * math.sqrt(20.0)
        window = self.mids[-self.N - 1:-1]
        hi = max(window)
        lo = min(window)
        half_rng = max((hi - lo) / 2.0, self.tick)
        ctr = (hi + lo) / 2.0

        up_break = mid > hi and self.imb_ema > -0.2
        dn_break = mid < lo and self.imb_ema < 0.2

        target = 0
        max_total = self.max_qty

        # ----- manage open trade -----
        if self.dir != 0:
            held = step - self.entry_step
            if self.dir > 0:
                self.best_price = max(self.best_price, mid)
                move = (mid - self.entry_price) / hv
                dd = (self.best_price - mid) / hv
                opp = dn_break
            else:
                self.best_price = min(self.best_price, mid)
                move = (self.entry_price - mid) / hv
                dd = (mid - self.best_price) / hv
                opp = up_break

            exit_now = False
            if held >= self.max_hold:
                exit_now = True
            elif move < -2.5:
                exit_now = True
            elif held >= self.min_hold and dd > 1.8:
                exit_now = True
            elif held >= self.min_hold and opp:
                exit_now = True

            if exit_now:
                self.dir = 0
                self.flat_since = step
                self.cooldown = 2
                target = 0
                max_total = 2 * self.max_qty
            else:
                conv = 0.6 + 0.4 * move
                conv = min(max(conv, 0.3), 1.6)
                conv *= (1.0 + 0.3 * self.dir * self.imb_ema)
                taper = 1.0 if held < 35 else max(0.2, (self.max_hold - held) / 15.0)
                ramp = min(1.0, (held + 1) / 4.0)
                size = int(round(self.base * conv * taper * ramp))
                size = max(1, min(size, self.max_pos))
                target = self.dir * size

        # ----- look for a new trade -----
        if self.dir == 0:
            if self.cooldown > 0:
                self.cooldown -= 1
                new_dir = 0
            else:
                new_dir = 0
                if up_break:
                    new_dir = 1
                elif dn_break:
                    new_dir = -1
                elif step - self.flat_since > 12:
                    pir = (mid - ctr) / half_rng
                    score = 0.6 * pir + 0.8 * self.imb_ema
                    if abs(score) > 0.25:
                        new_dir = 1 if score > 0 else -1
            if new_dir != 0:
                self.dir = new_dir
                self.entry_step = step
                self.entry_price = mid
                self.best_price = mid
                size = max(1, int(round(self.base * 0.6 * 0.25)))
                target = new_dir * size
                max_total = 2 * self.max_qty if np.sign(pos) == -new_dir else self.max_qty
            else:
                target = 0
                if pos != 0:
                    max_total = 2 * self.max_qty

        target = max(-self.max_pos, min(self.max_pos, target))
        delta = target - pos
        return self._orders_toward(delta, obs, max_total)
