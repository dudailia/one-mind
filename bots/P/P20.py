import math
import numpy as np


class Strategy:
    """
    Taipei branch, 2006. The ticker board is a fortune-teller.
    Prices ending in 8 bring prosperity (ba ~ fa), 88 is double prosperity,
    and anything with a 4 in it is death (si). Never trade in a cursed minute.
    Eighty-eight is a price that wants to go up.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.long_cap = self.max_pos          # happy to load up on luck
        self.short_cap = min(30, self.max_pos)  # shorting is for cursed tickers only

        self.prev_pos = 0
        self.prev_cash = None
        self.avg_px = None
        self.held_steps = 0
        self.cooldown = 0

    # ---------- fortune helpers ----------
    def _cents(self, p):
        return int(round(p / self.tick))

    def _px(self, c):
        return round(c * self.tick, 2)

    def _digits(self, c):
        return str(abs(int(c)))

    def _cursed(self, c):
        return "4" in self._digits(c)

    def _luck(self, c):
        """0 = plain, 1 = ends in 8, 2 = ends in 88, 3 = 88 and the yuan ends in 8 too."""
        s = self._digits(c)
        if self._cursed(c):
            return -1
        if not s.endswith("8"):
            return 0
        score = 1
        if s.endswith("88"):
            score = 2
            if len(s) >= 3 and s[-3] == "8":
                score = 3
        return score

    def _lucky_below(self, c, limit=40):
        for k in range(limit):
            x = c - k
            if x > 0 and self._luck(x) >= 1:
                return x
        return None

    def _lucky_above(self, c, limit=120, min_score=1):
        best = None
        for k in range(limit):
            x = c + k
            sc = self._luck(x)
            if sc >= min_score:
                return x
            if best is None and sc >= 1:
                best = x
        return best

    def _clean_price(self, c, direction):
        """Shift a price off any 4s. direction -1 moves down, +1 moves up."""
        for _ in range(20):
            if not self._cursed(c):
                return c
            c += direction
        return c

    def _cursed_minute(self, step):
        minute = step % 60
        return "4" in str(minute)

    # ---------- bookkeeping ----------
    def _update_basis(self, pos, cash):
        if self.prev_cash is None:
            self.prev_cash = cash
            self.prev_pos = pos
            return
        dpos = pos - self.prev_pos
        dcash = cash - self.prev_cash
        if dpos != 0:
            fill = -dcash / dpos if dpos != 0 else None
            if fill is not None and fill > 0 and math.isfinite(fill):
                prev = self.prev_pos
                if pos == 0:
                    self.avg_px = None
                elif prev == 0 or (prev > 0) != (pos > 0):
                    self.avg_px = fill
                    self.held_steps = 0
                elif abs(pos) > abs(prev):
                    if self.avg_px is None:
                        self.avg_px = fill
                    else:
                        self.avg_px = (self.avg_px * abs(prev) + fill * abs(dpos)) / abs(pos)
        if pos == 0:
            self.avg_px = None
            self.held_steps = 0
        else:
            self.held_steps += 1
        self.prev_pos = pos
        self.prev_cash = cash

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._decide(obs)
        except Exception:
            return []

    def _decide(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        self._update_basis(pos, cash)

        if self.cooldown > 0:
            self.cooldown -= 1

        # The almanac says: no trading in a minute with a 4 in it.
        if self._cursed_minute(step):
            return []

        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        mid = obs.get("mid")
        if bid is None or ask is None or mid is None:
            return []
        bid, ask, mid = float(bid), float(ask), float(mid)
        if not (math.isfinite(bid) and math.isfinite(ask) and bid > 0 and ask > bid):
            return []

        bid_c, ask_c, mid_c = self._cents(bid), self._cents(ask), self._cents(mid)
        spread_c = max(1, ask_c - bid_c)

        prices = obs.get("trade_prices") or []
        vols = obs.get("trade_volumes") or []
        tp = np.array(prices[-50:], dtype=float) if len(prices) else np.array([mid])

        # volatility in ticks
        if len(tp) >= 5:
            vol_c = float(np.std(np.diff(tp))) / self.tick
        else:
            vol_c = 2.0
        vol_c = max(1.0, min(vol_c, 50.0))

        # mood of the tape
        if len(tp) >= 20:
            short_m = float(np.mean(tp[-8:]))
            long_m = float(np.mean(tp[-30:]))
            drift_c = (short_m - long_m) / self.tick
        else:
            drift_c = 0.0
        flow = float(np.sum(vols[-15:])) if len(vols) else 0.0

        orders = []

        def add(side, typ, qty, price_c=None):
            qty = int(min(qty, self.max_qty))
            if qty <= 0 or len(orders) >= self.max_orders:
                return
            o = {"side": side, "type": typ, "qty": qty}
            if typ == "limit":
                o["price"] = self._px(price_c)
            orders.append(o)

        stop_c = max(30.0, 8.0 * vol_c)
        target_c = max(8.0, 3.0 * vol_c)

        # ================= LONG MANAGEMENT =================
        if pos > 0 and self.avg_px is not None:
            entry_c = self._cents(self.avg_px)
            loss_c = entry_c - mid_c
            bid_luck = self._luck(bid_c)

            # Stubborn: a lucky price is holding support, it will come back.
            if loss_c > stop_c and bid_luck < 1 and drift_c < 0:
                # cut only part of it, grudgingly
                add("sell", "market", max(1, min(pos, self.max_qty) // 2 + 1))
                self.cooldown = 15
            elif loss_c > 2.0 * stop_c:
                add("sell", "market", min(pos, self.max_qty))
                self.cooldown = 30
            else:
                # take profit only at a prosperous price; 88 preferred
                want_c = entry_c + int(target_c)
                tgt = self._lucky_above(max(want_c, bid_c + 1), min_score=2, limit=100)
                if tgt is None:
                    tgt = self._lucky_above(max(want_c, bid_c + 1))
                if tgt is not None:
                    tgt = max(tgt, ask_c)
                    tgt = self._clean_price(tgt, +1)
                    remaining = pos
                    # if we have held for "days", happily sell a slice at a nearer lucky price
                    if self.held_steps > 300 and mid_c > entry_c:
                        near = self._lucky_above(max(entry_c + 2, ask_c))
                        if near is not None and near < tgt:
                            q = min(remaining, self.max_qty)
                            add("sell", "limit", q, self._clean_price(near, +1))
                            remaining -= q
                    while remaining > 0 and len(orders) < self.max_orders - 2:
                        q = min(remaining, self.max_qty)
                        add("sell", "limit", q, tgt)
                        remaining -= q

        # ================= SHORT MANAGEMENT =================
        if pos < 0:
            entry_c = self._cents(self.avg_px) if self.avg_px is not None else mid_c
            loss_c = mid_c - entry_c
            if loss_c > stop_c:
                add("buy", "market", min(-pos, self.max_qty))
                self.cooldown = 20
            else:
                cover = self._lucky_below(min(entry_c - int(target_c * 0.7), bid_c))
                if cover is None:
                    cover = bid_c
                cover = self._clean_price(min(cover, bid_c), -1)
                remaining = -pos
                while remaining > 0 and len(orders) < self.max_orders - 2:
                    q = min(remaining, self.max_qty)
                    add("buy", "limit", q, cover)
                    remaining -= q
                # if the price lands right on 88 while short, the gods are angry: cover now
                if self._luck(ask_c) >= 2:
                    add("buy", "market", min(-pos, self.max_qty))

        # ================= NEW LONG ENTRIES =================
        room = self.long_cap - max(pos, 0)
        if pos >= 0 and room > 0 and self.cooldown == 0:
            support = self._lucky_below(bid_c)
            falling_knife = drift_c < -3.0 * vol_c and flow < 0
            if support is not None and not falling_knife:
                luck = self._luck(support)
                dist = mid_c - support
                if dist <= max(6, 2 * spread_c):
                    base = {1: 3, 2: 6, 3: 10}.get(luck, 2)
                    # buying more at a lucky price on the way down: stubborn averaging
                    if pos > 0 and self.avg_px is not None and support < self._cents(self.avg_px):
                        base = max(2, base // 2)
                    q = min(base, room, self.max_qty)
                    if q > 0 and not self._cursed(support):
                        add("buy", "limit", q, support)
                        room -= q

            # Eighty-eight is a price that wants to go up: lift a lucky ask.
            ask_luck = self._luck(ask_c)
            if ask_luck >= 2 and room > 0 and drift_c > -vol_c:
                q = min(4 if ask_luck == 2 else 8, room, self.max_qty)
                add("buy", "limit", q, ask_c)
                room -= q

        # ================= CURSED SHORTS (rare) =================
        if pos <= 0 and self.cooldown == 0:
            s = self._digits(bid_c)
            deep_curse = s.endswith("44") or s.endswith("4")
            if deep_curse and drift_c < -vol_c and flow < 0:
                room_s = self.short_cap - max(-pos, 0)
                if room_s > 0:
                    # sell from a clean price just above the curse
                    sell_c = self._clean_price(ask_c, +1)
                    q = min(3 if s.endswith("4") else 5, room_s)
                    if s.endswith("44"):
                        q = min(5, room_s)
                    add("sell", "limit", q, sell_c)

        # final sanity: no cursed prices in limit orders for buys
        clean = []
        for o in orders:
            if o["type"] == "limit":
                c = self._cents(o["price"])
                if self._cursed(c):
                    c = self._clean_price(c, -1 if o["side"] == "buy" else +1)
                    o["price"] = self._px(c)
                if o["price"] <= 0:
                    continue
            clean.append(o)
        return clean[: self.max_orders]
