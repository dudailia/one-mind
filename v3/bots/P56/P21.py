import math
import numpy as np


class Strategy:
    """
    Arcade day trader, 1999, direct-access box.
    The quote lags the real price for a moment after a move. When the bid jumps,
    lift the offers that haven't moved yet, then sell to the late buyers who show
    up seconds later. Never marry a position. Mirror image on the way down.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # How hard I hit
        self.move_cap = min(self.max_pos, 6 * self.max_qty)  # most I carry on one pop
        self.entry_clips = 4        # clips per step when picking off quotes
        self.jump_mult = 1.8        # jump must beat normal wiggle by this much
        self.follow = 0.6           # share of the jump I expect to still come

        # How fast I leave
        self.patient_steps = 3      # hold out for a profit on the offer
        self.max_hold = 8           # nobody came: hit the bid and go
        self.cooldown_steps = 4     # hands off the keys after a stop

        # Tape memory
        self.mids = []
        self.prev_bid = None
        self.prev_ask = None
        self.vol = self.tick
        self.avg_spread = None

        # Position memory
        self.last_pos = 0
        self.last_cash = None
        self.entry = None
        self.age = 0
        self.cooldown = 0

    # ---------- helpers ----------

    def _px(self, p):
        return round(round(p / self.tick) * self.tick, 6)

    def _slices(self, qty, room):
        out = []
        qty = int(qty)
        while qty > 0 and len(out) < room:
            q = min(qty, self.max_qty)
            out.append(q)
            qty -= q
        return out

    def _limit(self, side, price, qty):
        return {"side": side, "type": "limit",
                "price": self._px(price), "qty": int(qty)}

    def _market(self, side, qty):
        return {"side": side, "type": "market", "qty": int(qty)}

    def _track_position(self, pos, cash, mid):
        """Work out my average price from what the account did since last step."""
        if self.last_cash is None:
            self.last_cash = cash
        dpos = pos - self.last_pos
        if pos == 0:
            self.entry = None
            self.age = 0
        elif dpos != 0:
            fill = -(cash - self.last_cash) / dpos
            if not math.isfinite(fill) or abs(fill - mid) > 0.1 * abs(mid) + self.tick:
                fill = mid
            if self.last_pos == 0 or self.last_pos * pos < 0:
                self.entry = fill
                self.age = 0
            elif abs(pos) > abs(self.last_pos):
                old = self.entry if self.entry is not None else fill
                self.entry = (old * abs(self.last_pos) + fill * abs(dpos)) / abs(pos)
                self.age = max(0, self.age - 1)
            else:
                self.age += 1
        else:
            self.age += 1
        if pos != 0 and self.entry is None:
            self.entry = mid
        self.last_pos = pos
        self.last_cash = cash

    def _signal(self, bid, ask, mid, vols):
        """+1 if the stock just popped, -1 if it just dropped, with move size."""
        if len(self.mids) < 8 or self.prev_bid is None:
            return 0, 0.0
        d1 = mid - self.mids[-1]
        d2 = mid - self.mids[-2]
        thr = max(self.tick, self.jump_mult * self.vol)
        flow = sum(vols[-6:]) if vols else 0

        eps = 1e-9
        if d1 > eps and bid > self.prev_bid + eps:
            if (d1 >= thr - eps or d2 >= 1.4 * thr - eps) and flow >= 0:
                return 1, max(d1, d2)
        if d1 < -eps and ask < self.prev_ask - eps:
            if (d1 <= -thr + eps or d2 <= -1.4 * thr + eps) and flow <= 0:
                return -1, max(-d1, -d2)
        return 0, 0.0

    def _pick_off(self, sig, move, bids, asks, mid, pos, room):
        """Take every quote still sitting at the old price."""
        orders = []
        capacity = self.move_cap - sig * pos
        if capacity <= 0 or room <= 0:
            return orders

        book = asks if sig > 0 else bids
        side = "buy" if sig > 0 else "sell"
        fair = mid + sig * self.follow * move
        spread = asks[0][0] - bids[0][0]
        eps = 1e-9

        # Classic lag: near side jumped, far side is asleep
        if sig > 0:
            asleep = asks[0][0] <= self.prev_ask + eps
        else:
            asleep = bids[0][0] >= self.prev_bid - eps
        asleep = asleep and spread <= self.avg_spread + self.tick

        clips = min(room, self.entry_clips)
        for i, (price, qty) in enumerate(book):
            stale = sig * (fair - price) >= -eps
            if not stale and not (i == 0 and asleep):
                break
            want = min(int(qty), capacity)
            for q in self._slices(want, clips - len(orders)):
                orders.append(self._limit(side, price, q))
                capacity -= q
            if capacity <= 0 or len(orders) >= clips:
                break
        return orders

    def _get_out(self, sig, bid, ask, pos):
        """Feed the late crowd, or bail."""
        d = 1 if pos > 0 else -1
        side = "sell" if d > 0 else "buy"
        size = abs(pos)
        touch = bid if d > 0 else ask      # price I can hit right now
        far = ask if d > 0 else bid        # price where the crowd pays me
        pnl_now = d * (touch - self.entry)
        spread = ask - bid

        stop = max(3 * self.tick, 1.5 * spread, 2.5 * self.vol)
        target = max(2 * self.tick, 1.5 * self.vol)

        # Wrong, or the stock turned on me: out at market
        if pnl_now <= -stop or sig == -d:
            if pnl_now < 0:
                self.cooldown = self.cooldown_steps
            return [self._market(side, q)
                    for q in self._slices(size, self.max_orders)]

        # Nobody showed up in time
        if self.age >= self.max_hold:
            return [self._market(side, q)
                    for q in self._slices(size, self.max_orders)]

        orders = []
        left = size

        # The bid came to me: sell right into it
        if pnl_now >= target - 1e-9:
            hit = left if sig != d else (left + 1) // 2
            for q in self._slices(hit, self.max_orders):
                orders.append(self._limit(side, touch, q))
                left -= q

        # The rest goes one tick inside, first in line for the late buyers
        if left > 0:
            price = far - d * self.tick
            if d * (price - touch) < self.tick - 1e-9:
                price = far
            if self.age <= self.patient_steps:
                floor = self.entry + d * self.tick
                if d * (price - floor) < 0:
                    if d > 0:
                        price = math.ceil(floor / self.tick - 1e-6) * self.tick
                    else:
                        price = math.floor(floor / self.tick + 1e-6) * self.tick
            for q in self._slices(left, self.max_orders - len(orders)):
                orders.append(self._limit(side, price, q))
        return orders

    def _remember(self, bid, ask, mid):
        if self.mids:
            # Cap the shock so one jump doesn't blind me to the next
            chg = min(abs(mid - self.mids[-1]), 4 * self.vol + self.tick)
            self.vol = max(0.3 * self.tick, 0.94 * self.vol + 0.06 * chg)
        spread = ask - bid
        if self.avg_spread is None:
            self.avg_spread = spread
        else:
            self.avg_spread = 0.95 * self.avg_spread + 0.05 * spread
        self.mids.append(mid)
        if len(self.mids) > 50:
            self.mids = self.mids[-50:]
        self.prev_bid = bid
        self.prev_ask = ask

    # ---------- main loop ----------

    def on_tick(self, obs: dict) -> list[dict]:
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0) or 0)
        cash = float(obs.get("cash", 0.0) or 0.0)

        # One-sided book: no price to trade off, so just get flat if I can
        if not bids or not asks:
            if pos > 0 and bids:
                return [self._market("sell", q)
                        for q in self._slices(pos, self.max_orders)]
            if pos < 0 and asks:
                return [self._market("buy", q)
                        for q in self._slices(-pos, self.max_orders)]
            return []

        bid = float(bids[0][0])
        ask = float(asks[0][0])
        mid = 0.5 * (bid + ask)
        vols = list(obs.get("trade_volumes") or [])

        self._track_position(pos, cash, mid)
        if self.avg_spread is None:
            self.avg_spread = ask - bid

        sig, move = self._signal(bid, ask, mid, vols)
        if self.cooldown > 0:
            self.cooldown -= 1

        orders = []
        if pos == 0:
            if sig != 0 and self.cooldown == 0:
                orders = self._pick_off(sig, move, bids, asks, mid,
                                        pos, self.max_orders)
        else:
            d = 1 if pos > 0 else -1
            fresh = self.age <= 1 and abs(pos) < self.move_cap
            if sig == d and fresh and self.cooldown == 0:
                # Still running and quotes still asleep: load up before I sell
                orders = self._pick_off(sig, move, bids, asks, mid,
                                        pos, self.max_orders)
            if not orders:
                orders = self._get_out(sig, bid, ask, pos)

        self._remember(bid, ask, mid)
        return orders[:self.max_orders]
