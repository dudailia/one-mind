import math
import numpy as np


class Strategy:
    """
    Lagos, 2007. Bank stocks running, the board is thin, and whoever shows
    size moves the price. So we never show size on the way in.

    - Accumulate quietly into weakness: small passive bids at or under the
      bid when price sags below its trend or sellers are dumping.
    - Let others push it: hold while buyers take the offer.
    - Sell into the excitement: when the tape runs hot and price stretches
      above trend and our cost, feed stock out on the offer to the chasers.
    - Ride it heavy (client margin), but if the boom cracks hard below our
      cost, get out before the call-over crowd does.

    "In this market the patient buyer eats first."
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.fast = None
        self.slow = None
        self.vol = None
        self.a_fast = 2.0 / (8 + 1)
        self.a_slow = 2.0 / (60 + 1)
        self.a_vol = 2.0 / (40 + 1)
        self.prev_mid = None

        self.last_pos = 0
        self.last_cash = None
        self.avg_cost = None

        self.peak_since_entry = None
        self.cooldown = 0

    # ------------------------------------------------------------------ utils
    def _r(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _valid(self, x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    def _update_cost(self, pos, cash):
        if self.last_cash is None:
            self.last_cash = cash
            self.last_pos = pos
            return
        dpos = pos - self.last_pos
        dcash = cash - self.last_cash
        if dpos != 0:
            px = -dcash / dpos if dpos != 0 else None
            if px is not None and math.isfinite(px) and px > 0:
                if self.last_pos == 0 or (self.last_pos > 0) != (pos > 0) and pos != 0:
                    # new position or flipped through zero
                    self.avg_cost = px if pos != 0 else None
                elif abs(pos) > abs(self.last_pos):
                    # adding to position
                    old = self.avg_cost if self.avg_cost is not None else px
                    self.avg_cost = (old * abs(self.last_pos) + px * abs(dpos)) / abs(pos)
                # reducing: cost unchanged
            if pos == 0:
                self.avg_cost = None
        self.last_pos = pos
        self.last_cash = cash

    # ---------------------------------------------------------------- on_tick
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        self._update_cost(pos, cash)

        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._valid(mid):
            if self._valid(bb) and self._valid(ba):
                mid = 0.5 * (bb + ba)
            elif self._valid(bb):
                mid = bb
            elif self._valid(ba):
                mid = ba
            else:
                return []
        if not self._valid(bb):
            bb = mid - self.tick
        if not self._valid(ba):
            ba = mid + self.tick
        spread = max(ba - bb, self.tick)

        # trend and volatility
        if self.fast is None:
            self.fast = self.slow = mid
            self.vol = max(mid * 0.002, self.tick)
            self.prev_mid = mid
        else:
            self.fast += self.a_fast * (mid - self.fast)
            self.slow += self.a_slow * (mid - self.slow)
            r = abs(mid - self.prev_mid)
            self.vol += self.a_vol * (r - self.vol)
            self.prev_mid = mid
        vol = max(self.vol, self.tick)

        step = int(obs.get("step", 0))
        if step < 10:
            return []  # watch the board before showing anything

        # tape: who is aggressive?
        tv = obs.get("trade_volumes") or []
        recent = tv[-20:]
        abs_v = sum(abs(v) for v in recent)
        flow = (sum(recent) / abs_v) if abs_v > 0 else 0.0
        short_recent = tv[-6:]
        abs_s = sum(abs(v) for v in short_recent)
        flow_s = (sum(short_recent) / abs_s) if abs_s > 0 else 0.0

        # book depth imbalance
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bdepth = sum(q for _, q in bids[:3]) if bids else 0
        adepth = sum(q for _, q in asks[:3]) if asks else 0
        depth_imb = (bdepth - adepth) / (bdepth + adepth) if (bdepth + adepth) > 0 else 0.0

        stretch = (mid - self.slow) / (vol * 4.0)  # >0 rich vs trend, <0 cheap
        momentum = (self.fast - self.slow) / (vol * 4.0)

        weakness = (-stretch) * 0.6 + (-flow) * 0.4
        excitement = stretch * 0.5 + flow * 0.3 + flow_s * 0.2 + max(momentum, 0) * 0.3

        orders = []
        n_left = self.max_orders

        # ---- risk: boom cracks below our cost -> get out, don't wait
        if pos > 0 and self.avg_cost is not None:
            if self.peak_since_entry is None:
                self.peak_since_entry = mid
            self.peak_since_entry = max(self.peak_since_entry, mid)
            loss_from_cost = (self.avg_cost - mid) / vol
            if loss_from_cost > 12 and momentum < -0.3 and flow < -0.2:
                qty_out = min(pos, self.max_qty * 3)
                while qty_out > 0 and n_left > 0:
                    q = min(self.max_qty, qty_out)
                    orders.append({"side": "sell", "type": "market", "qty": q})
                    qty_out -= q
                    n_left -= 1
                self.cooldown = 15
                return orders
        else:
            self.peak_since_entry = None

        # stray short (shouldn't happen) -> cover quietly
        if pos < 0:
            q = min(-pos, self.max_qty)
            orders.append({"side": "buy", "type": "limit", "price": self._r(bb + (self.tick if spread > self.tick else 0)), "qty": q})
            return orders

        if self.cooldown > 0:
            self.cooldown -= 1

        room = self.max_pos - pos

        # ---- distribute into excitement
        sell_qty = 0
        if pos > 0:
            in_profit = self.avg_cost is None or mid > self.avg_cost + 2 * self.tick
            if excitement > 0.35 and in_profit:
                frac = min(1.0, 0.25 + 0.5 * (excitement - 0.35))
                sell_qty = max(1, int(round(pos * frac)))
            elif excitement > 0.8:
                sell_qty = max(1, int(round(pos * 0.3)))
            # trailing: gave back a lot after a run, while still above cost
            if (self.peak_since_entry is not None and self.avg_cost is not None
                    and mid > self.avg_cost and (self.peak_since_entry - mid) > 6 * vol
                    and flow < -0.3):
                sell_qty = max(sell_qty, int(round(pos * 0.3)))
        sell_qty = min(sell_qty, pos)

        if sell_qty > 0:
            # chasers are lifting the offer: sit on it, ladder up a little
            base = ba if flow_s > 0.4 else max(ba - self.tick, bb + self.tick)
            levels = [0, 1, 2]
            per = max(1, int(math.ceil(sell_qty / len(levels))))
            remaining = sell_qty
            for k in levels:
                if remaining <= 0 or n_left <= 0:
                    break
                q = min(per, remaining, self.max_qty)
                px = self._r(base + k * self.tick)
                if px <= bb:
                    px = self._r(bb + self.tick)
                orders.append({"side": "sell", "type": "limit", "price": px, "qty": q})
                remaining -= q
                n_left -= 1
            return orders

        # ---- accumulate quietly into weakness
        if room > 0 and self.cooldown == 0 and n_left > 0:
            if weakness > 0.15 and excitement < 0.3:
                # never show size: small clips, sit at or under the bid
                clip = 2 + int(min(4, weakness * 4))
                clip = min(clip, self.max_qty, room)
                if flow < -0.5 or depth_imb < -0.4:
                    # sellers still hitting: lean one tick under, let them come
                    px = bb - self.tick
                else:
                    px = bb
                orders.append({"side": "buy", "type": "limit", "price": self._r(px), "qty": clip})
                n_left -= 1
                room -= clip
                # a second, deeper resting clip to catch a flush
                if room > 0 and n_left > 0 and weakness > 0.5:
                    q2 = min(clip, room, self.max_qty)
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._r(px - max(2 * self.tick, round(vol / self.tick) * self.tick)),
                                   "qty": q2})
                    n_left -= 1
            elif pos < self.max_pos * 0.3 and momentum > 0 and excitement < 0.2 and spread > self.tick:
                # boom is on but we're light: a quiet bid inside the spread
                q = min(2, room)
                orders.append({"side": "buy", "type": "limit", "price": self._r(bb + self.tick), "qty": q})

        return orders
