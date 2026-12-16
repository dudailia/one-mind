import math
import numpy as np


class Strategy:
    """
    "I've seen this movie four times; it ends badly."

    Old Buenos Aires hand. Sells every rally to the optimists, keeps the book
    small, and only buys when the street is bleeding -- a real panic, with
    sellers dumping at any price. Longs are a quick trade, never a marriage:
    the floor always gives way eventually.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Keep exposure small -- never use the full limit.
        self.max_short = int(0.40 * self.max_pos)
        self.max_long = int(0.30 * self.max_pos)

        self.mids = []
        self.hist_len = 400
        self.fast_ema = None
        self.slow_ema = None
        self.a_fast = 2.0 / (10 + 1)
        self.a_slow = 2.0 / (60 + 1)

        self.last_pos = 0
        self.last_mid = None
        self.avg_entry = 0.0
        self.long_since = None      # step when current long was opened
        self.cooldown_until = -1    # after a stop, sit on hands a while

    # ---------- helpers ----------
    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _update_entry(self, pos, mid_prev):
        d = pos - self.last_pos
        if d == 0 or mid_prev is None:
            return
        px = mid_prev
        if self.last_pos == 0 or (self.last_pos > 0) == (d > 0) and pos != 0 and (pos > 0) == (self.last_pos > 0):
            # adding to the same side (or opening)
            tot = abs(self.last_pos) + abs(d)
            if tot > 0:
                self.avg_entry = (self.avg_entry * abs(self.last_pos) + px * abs(d)) / tot
        elif pos == 0:
            self.avg_entry = 0.0
        elif (pos > 0) != (self.last_pos > 0):
            # flipped through zero
            self.avg_entry = px
        # reducing: avg entry unchanged

    def _orders(self, side, qty, price, otype="limit"):
        out = []
        qty = int(qty)
        while qty > 0 and len(out) < self.max_orders:
            q = min(qty, self.max_qty)
            o = {"side": side, "type": otype, "qty": q}
            if otype == "limit":
                o["price"] = self._rp(price)
            out.append(o)
            qty -= q
        return out

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        bid = float(obs.get("best_bid", 0) or 0)
        ask = float(obs.get("best_ask", 0) or 0)
        mid = float(obs.get("mid", 0) or 0)
        if mid <= 0 or not math.isfinite(mid):
            if bid > 0 and ask > 0:
                mid = 0.5 * (bid + ask)
            else:
                return []
        if bid <= 0:
            bid = mid - self.tick
        if ask <= 0 or ask <= bid:
            ask = bid + self.tick

        # bookkeeping on fills
        self._update_entry(pos, self.last_mid)
        if pos > 0 and self.last_pos <= 0:
            self.long_since = step
        if pos <= 0:
            self.long_since = None
        self.last_pos = pos
        self.last_mid = mid

        self.mids.append(mid)
        if len(self.mids) > self.hist_len:
            self.mids = self.mids[-self.hist_len:]
        if self.fast_ema is None:
            self.fast_ema = mid
            self.slow_ema = mid
        else:
            self.fast_ema += self.a_fast * (mid - self.fast_ema)
            self.slow_ema += self.a_slow * (mid - self.slow_ema)

        n = len(self.mids)
        if n < 30:
            return []  # watch before acting; he's seen enough to be patient

        arr = np.asarray(self.mids[-100:], dtype=float)
        rets = np.diff(np.log(np.maximum(arr, 1e-9)))
        vol = float(np.std(rets[-60:])) if len(rets) > 5 else 0.0
        vol = max(vol, 1e-5)
        px_std = float(np.std(arr[-60:]))
        px_std = max(px_std, 2 * self.tick, mid * vol)

        z = (mid - self.slow_ema) / px_std
        mom = (self.fast_ema - self.slow_ema) / px_std

        # drawdown from recent high, scaled by vol
        look = arr[-50:]
        hi = float(np.max(look))
        drop = math.log(hi / mid) if mid > 0 else 0.0
        drop_sig = drop / (vol * math.sqrt(len(look)))

        # who's hitting whom: seller-initiated share of recent volume
        tv = obs.get("trade_volumes", []) or []
        tv = [float(v) for v in tv[-25:]]
        sell_v = sum(-v for v in tv if v < 0)
        buy_v = sum(v for v in tv if v > 0)
        tot_v = sell_v + buy_v
        sell_frac = sell_v / tot_v if tot_v > 0 else 0.5

        short_ret = math.log(arr[-1] / arr[-6]) if n >= 6 else 0.0

        orders = []

        # ---------------- PANIC: the only time he buys ----------------
        panic = (z < -2.2 and drop_sig > 1.6 and sell_frac > 0.65 and short_ret < 0)
        deep_panic = panic and z < -3.0 and sell_frac > 0.75

        if panic and step >= self.cooldown_until:
            if pos < 0:
                # cover the short into the blood -- this is where you get paid
                orders += self._orders("buy", -pos, ask + self.tick)
                return orders
            target = self.max_long if deep_panic else self.max_long // 2
            need = target - pos
            if need > 0:
                # step in with bids; cross only in true capitulation
                px = ask if deep_panic else bid + self.tick
                orders += self._orders("buy", min(need, self.max_qty), px)
            return orders

        # ---------------- Managing a long: rent it, never own it ----------------
        if pos > 0:
            held = step - self.long_since if self.long_since is not None else 0
            entry = self.avg_entry if self.avg_entry > 0 else mid
            gain = (mid - entry) / px_std
            # floor gave way: get out, then sit out
            if mid < entry - 2.5 * px_std:
                orders += self._orders("sell", pos, bid - self.tick)
                self.cooldown_until = step + 40
                return orders
            # any decent bounce -> sell it to the optimists
            if gain > 0.8 or z > -0.3:
                orders += self._orders("sell", pos, max(ask - self.tick, bid + self.tick))
                return orders
            # time stop: a dead-cat bounce that never comes
            if held > 120:
                orders += self._orders("sell", min(pos, self.max_qty), bid)
                return orders
            # otherwise park an offer above the market
            orders += self._orders("sell", pos, max(mid + 1.0 * px_std, ask))
            return orders

        # ---------------- Shorts: sell strength ----------------
        if pos < 0:
            entry = self.avg_entry if self.avg_entry > 0 else mid
            # moderate risk: the optimists can be right for a while -- cut it
            if mid > entry + 3.5 * px_std and z > 2.5:
                orders += self._orders("buy", -pos, ask + self.tick)
                self.cooldown_until = step + 30
                return orders
            # back below fair -> take some off the table
            if z < -1.0:
                q = min(-pos, max(self.max_qty // 2, 1))
                orders += self._orders("buy", q, bid + self.tick)
            elif z < -0.2:
                q = min(-pos, 3)
                orders += self._orders("buy", q, bid)

        # rally detection: price stretched above fair and buyers getting greedy
        if step >= self.cooldown_until and len(orders) < self.max_orders:
            if z > 0.8 and (mom > 0 or short_ret > 0):
                # target short scales with how silly the rally looks
                frac = min(1.0, (z - 0.8) / 2.0 + 0.25)
                target = -int(round(self.max_short * frac))
                need = pos - target
                if need > 0:
                    if z > 2.0 and sell_frac < 0.35:
                        # euphoria -- hit the bid, don't wait
                        px = bid
                    else:
                        # lean on the offer, let them come to me
                        px = max(ask, bid + self.tick)
                    orders += self._orders("sell", min(need, self.max_qty), px)
                    # a second layer higher up for the true believers
                    if need > self.max_qty and len(orders) < self.max_orders:
                        orders += self._orders("sell", min(need - self.max_qty, self.max_qty),
                                               px + 0.5 * px_std)
            elif pos == 0 and z > 0.3:
                # quiet strength: dangle a small offer above the market
                orders += self._orders("sell", 3, ask + max(self.tick, 0.5 * px_std))

        return orders[: self.max_orders]
