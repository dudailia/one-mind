import math
import numpy as np


class Strategy:
    """
    Ring jobber, Bombay, 1992. Prices move because a big operator moves them.
    Watch the volume, buy behind the big man, add when he proves right,
    and be out of the door the moment he starts feeding stock to the crowd.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # tape memory
        self.prev_tape = None
        self.n = 0
        self.net_fast = 0.0
        self.gross_fast = 0.0
        self.net_slow = 0.0
        self.gross_slow = 0.0
        self.gross_base = 0.0

        # price memory
        self.mids = []
        self.ema = None
        self.vol = self.tick

        # position memory
        self.last_pos = 0
        self.last_aggr = 0      # +1 bought at market, -1 sold at market, 0 none
        self.side = 0
        self.entry = 0.0
        self.best = 0.0
        self.held = 0
        self.cooldown = 0
        self.leaving = False

        # temperament
        self.warmup = 20
        self.feeler = int(0.2 * self.max_pos)
        self.follow = int(0.6 * self.max_pos)
        self.full = self.max_pos
        self.bear_size = int(0.5 * self.max_pos)

    # ---------- reading the tape ----------
    def _new_trades(self, prices, volumes):
        tape = list(zip(prices, volumes))
        prev = self.prev_tape
        self.prev_tape = tape
        if prev is None or not tape:
            return []
        if not prev:
            return tape
        for shift in range(len(prev) + 1):
            keep = prev[shift:]
            k = len(keep)
            if k <= len(tape) and tape[:k] == keep:
                return tape[k:]
        return tape

    def _read_flow(self, obs, pos):
        fresh = self._new_trades(obs.get("trade_prices") or [],
                                 obs.get("trade_volumes") or [])
        net = float(sum(v for _, v in fresh))
        gross = float(sum(abs(v) for _, v in fresh))

        # my own shouting in the ring is not the operator's buying
        mine = pos - self.last_pos
        if mine != 0 and self.last_aggr * mine > 0:
            net -= mine
            gross = max(gross - abs(mine), abs(net))

        self.n += 1
        af = max(0.15, 1.0 / self.n)
        am = max(0.04, 1.0 / self.n)
        ab = max(0.01, 1.0 / self.n)
        self.net_fast += af * (net - self.net_fast)
        self.gross_fast += af * (gross - self.gross_fast)
        self.net_slow += am * (net - self.net_slow)
        self.gross_slow += am * (gross - self.gross_slow)
        self.gross_base += ab * (gross - self.gross_base)

        base = self.gross_base + 1e-9
        fast = self.net_fast / (self.gross_fast + 0.25 * base)
        slow = self.net_slow / (self.gross_slow + 0.25 * base)
        ratio = self.gross_fast / base
        return fast, slow, ratio

    def _read_price(self, mid):
        if self.mids:
            move = abs(mid - self.mids[-1])
            self.vol += 0.05 * (move - self.vol)
        self.mids.append(mid)
        if len(self.mids) > 60:
            self.mids.pop(0)
        if self.ema is None:
            self.ema = mid
        else:
            self.ema += 0.08 * (mid - self.ema)

    # ---------- sending orders ----------
    def _slice(self, side, qty, price):
        orders = []
        qty = int(qty)
        price = round(max(self.tick, price), 2)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_qty)
            orders.append({"side": side, "type": "limit",
                           "price": price, "qty": int(q)})
            qty -= q
        return orders

    def _dump(self, pos):
        """No haggling when the operator is leaving. Hit whatever is there."""
        side = "sell" if pos > 0 else "buy"
        qty = abs(pos)
        orders = []
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            qty -= q
        self.last_aggr = -1 if pos > 0 else 1
        return orders

    def _chase(self, direction, qty, bid, ask, urgent):
        """Get in behind the big man: pay up if hot, else lean on the quote."""
        spread = max(self.tick, ask - bid)
        cheap = spread <= max(2.0 * self.tick, 3.0 * self.vol)
        if urgent or cheap:
            self.last_aggr = direction
            slip = self.tick * (2 if urgent else 0)
            if direction > 0:
                return self._slice("buy", qty, ask + slip)
            return self._slice("sell", qty, bid - slip)
        self.last_aggr = 0
        if direction > 0:
            return self._slice("buy", qty, min(bid + self.tick, ask - self.tick))
        return self._slice("sell", qty, max(ask - self.tick, bid + self.tick))

    # ---------- the ring ----------
    def on_tick(self, obs: dict) -> list:
        pos = int(obs.get("position", 0) or 0)
        mid = obs.get("mid")
        if mid is None or not math.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)

        fast, slow, ratio = self._read_flow(obs, pos)
        self._read_price(mid)
        self.last_aggr = 0

        # keep track of the running position
        side = 1 if pos > 0 else (-1 if pos < 0 else 0)
        if side != self.side:
            if side == 0:
                self.cooldown = 12 if self.leaving else 4
            else:
                self.entry = mid
                self.best = mid
            self.held = 0
            self.leaving = False
            self.side = side
        elif side != 0:
            self.held += 1
            if abs(pos) > abs(self.last_pos):
                added = abs(pos) - abs(self.last_pos)
                self.entry += (mid - self.entry) * added / float(abs(pos))
            self.best = max(self.best, mid) if side > 0 else min(self.best, mid)
        self.last_pos = pos

        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        if (not obs.get("bids") or not obs.get("asks")
                or bid is None or ask is None
                or not math.isfinite(bid) or not math.isfinite(ask)):
            return self._dump(pos) if (pos != 0 and self.leaving) else []
        bid, ask = float(bid), float(ask)
        spread = max(self.tick, ask - bid)

        if self.leaving and pos != 0:
            return self._dump(pos)

        back = self.mids[-11] if len(self.mids) > 10 else self.mids[0]
        drift = mid - back
        trail = max(8.0 * self.vol, 2.5 * spread, 5.0 * self.tick)

        # ----- first question always: is the operator getting out? -----
        if pos != 0:
            s = side
            gain = s * (mid - self.entry)
            run = s * (self.best - self.entry)
            giveback = s * (self.best - mid)

            turned = s * fast < -0.30 and ratio > 0.8
            faded = s * slow < -0.12 and s * fast < 0.0
            # heavy volume, price going nowhere after a run: he is feeding us
            churning = (self.held > 10 and run > trail and ratio > 1.4
                        and s * drift <= 0 and s * fast < 0.20)
            stopped = giveback > trail
            # rumour was only a rumour
            stale = self.held > 60 and gain <= 0 and s * slow < 0.08

            if turned or faded or churning or stopped or stale:
                self.leaving = True
                return self._dump(pos)

        if self.n < self.warmup:
            return []
        if self.cooldown > 0:
            self.cooldown -= 1
            return []

        # ----- second question: is the big man buying? -----
        loud = fast > 0.38 and ratio > 1.30 and mid >= self.ema
        quiet = slow > 0.24 and fast > 0.10 and mid >= self.ema
        whisper = fast > 0.28 and ratio > 1.05 and drift >= 0

        if pos >= 0:
            target = 0
            if loud and slow > 0.10:
                target = self.follow
            elif loud or quiet:
                target = int(0.4 * self.max_pos)
            elif whisper:
                target = self.feeler

            # he is proving right: borrow more and go all the way in
            if pos > 0 and mid - self.entry > 0.4 * trail:
                if fast > 0.15 and slow > 0.10:
                    target = self.full

            target = min(target, self.max_pos)
            if target > pos:
                want = min(target - pos, 3 * self.max_qty)
                return self._chase(1, want, bid, ask, loud and ratio > 1.6)
            if pos > 0:
                return []

        # ----- bear operator hammering the stock: sell behind him, smaller -----
        hammer = (fast < -0.45 and slow < -0.12 and ratio > 1.40
                  and mid < self.ema and drift < 0)
        if pos <= 0 and hammer:
            target = self.bear_size
            if target > -pos:
                want = min(target + pos, 2 * self.max_qty)
                return self._chase(-1, want, bid, ask, ratio > 1.8)

        return []
