import math
import numpy as np


class Strategy:
    """
    A 1993 LIFFE floor local, trading for his own account, translated to FLSH.

    How he thinks:
      - Edge comes from standing in the pit and making a price: bid a tick, offer a tick.
      - Read the pit. Watch who is hitting and who is lifting, and see where the size is
        stacked. When paper (big one-way flow) comes in, step out of its way or ride it
        for a few ticks.
      - Never marry a position. If it isn't working within a few ticks or a few moments,
        scratch it. Take the small loss and keep the next trade.
      - Keep size small relative to the deck. Lean the quotes to get flat. Don't carry
        a big position, because a big position is how a local goes bust.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Local's personal limits: well inside the exchange limit.
        self.comfort_pos = max(10, int(self.max_pos * 0.4))   # where he starts leaning hard
        self.hard_pos = max(20, int(self.max_pos * 0.8))      # never beyond this

        # Book-keeping for the position (his "card").
        self.last_pos = 0
        self.last_cash = None
        self.avg_cost = 0.0
        self.entry_step = 0
        self.best_mark = 0.0       # best unrealised P&L/share seen on this position

        # Pit-reading state.
        self.last_trade_len = 0
        self.prev_trades_tail = None
        self.flow_ema = 0.0
        self.vol_ema = None
        self.last_mid = None

        # Riding the paper.
        self.ride_dir = 0
        self.ride_until = -1
        self.cooldown_until = -1

    # ---------- helpers ----------
    def _round_down(self, p):
        return math.floor(p / self.tick + 1e-9) * self.tick

    def _round_up(self, p):
        return math.ceil(p / self.tick - 1e-9) * self.tick

    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 6)

    def _update_card(self, pos, cash, step):
        """Track average cost from position and cash changes."""
        if self.last_cash is None:
            self.last_cash = cash
            self.last_pos = pos
            return
        dpos = pos - self.last_pos
        dcash = cash - self.last_cash
        if dpos != 0:
            fill_px = -dcash / dpos  # average fill price of this step's trades
            old = self.last_pos
            if old == 0 or (old > 0) == (dpos > 0):
                # adding to the position (or opening a new one)
                tot = abs(old) + abs(dpos)
                self.avg_cost = (self.avg_cost * abs(old) + fill_px * abs(dpos)) / tot if tot else fill_px
                if old == 0:
                    self.entry_step = step
                    self.best_mark = 0.0
            else:
                # reducing the position, or flipping through flat
                if abs(dpos) > abs(old):
                    self.avg_cost = fill_px
                    self.entry_step = step
                    self.best_mark = 0.0
                elif pos == 0:
                    self.avg_cost = 0.0
                    self.best_mark = 0.0
        self.last_pos = pos
        self.last_cash = cash

    def _new_trades(self, prices, vols):
        """Return signed volumes for trades that happened since the last look."""
        n = len(vols)
        if n == 0:
            self.prev_trades_tail = None
            return []
        tail = (tuple(prices[-3:]), tuple(vols[-3:]))
        if self.prev_trades_tail is None:
            new = list(vols[-5:])
        elif tail == self.prev_trades_tail and n == self.last_trade_len:
            new = []
        elif n < 50:
            k = max(0, n - self.last_trade_len)
            new = list(vols[-k:]) if k > 0 else []
        else:
            # Window is full, so find the overlap by matching the previous tail.
            new = []
            pt, pv = self.prev_trades_tail
            m = len(pv)
            found = False
            for start in range(n - m, -1, -1):
                if tuple(vols[start:start + m]) == pv and tuple(prices[start:start + m]) == pt:
                    new = list(vols[start + m:])
                    found = True
                    break
            if not found:
                new = list(vols[-10:])
        self.prev_trades_tail = tail
        self.last_trade_len = n
        return new

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        prices = obs.get("trade_prices") or []
        vols = obs.get("trade_volumes") or []

        self._update_card(pos, cash, step)

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")
        try:
            bb = float(bb) if bb is not None else None
            ba = float(ba) if ba is not None else None
            mid = float(mid) if mid is not None else None
        except Exception:
            return []
        if bb is not None and (math.isnan(bb) or bb <= 0):
            bb = None
        if ba is not None and (math.isnan(ba) or ba <= 0):
            ba = None
        if mid is None or math.isnan(mid):
            if bb is not None and ba is not None:
                mid = 0.5 * (bb + ba)
            elif prices:
                mid = float(prices[-1])
            else:
                return []

        tick = self.tick

        # ----- volatility: how many ticks does it move per step -----
        if self.last_mid is not None:
            d = abs(mid - self.last_mid) / tick
            self.vol_ema = d if self.vol_ema is None else 0.9 * self.vol_ema + 0.1 * d
        self.last_mid = mid
        vol_ticks = max(1.0, self.vol_ema if self.vol_ema is not None else 1.0)

        # ----- read the pit: trade flow -----
        new = self._new_trades(prices, vols)
        step_flow = float(sum(new)) if new else 0.0
        self.flow_ema = 0.7 * self.flow_ema + 0.3 * step_flow
        recent = vols[-15:] if vols else []
        gross = sum(abs(v) for v in recent) + 1e-9
        flow_ratio = sum(recent) / gross if recent else 0.0   # -1..+1

        # ----- read the pit: where is the size stacked -----
        bq = sum(q for _, q in bids[:3]) if bids else 0
        aq = sum(q for _, q in asks[:3]) if asks else 0
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0  # +: bids heavier
        top_bq = bids[0][1] if bids else 0
        top_aq = asks[0][1] if asks else 0

        orders = []

        # ----- position management: the scratch rule -----
        if pos != 0 and self.avg_cost > 0:
            sgn = 1 if pos > 0 else -1
            exit_px = bb if (pos > 0 and bb is not None) else (ba if (pos < 0 and ba is not None) else mid)
            mark_ticks = sgn * (exit_px - self.avg_cost) / tick
            self.best_mark = max(self.best_mark, mark_ticks)
            held = step - self.entry_step

            stop = -max(3.0, 2.5 * vol_ticks)              # wrong by a few ticks: get out
            giveback = self.best_mark - mark_ticks
            flow_against = (sgn > 0 and flow_ratio < -0.5 and imb < -0.2) or \
                           (sgn < 0 and flow_ratio > 0.5 and imb > 0.2)
            stale = held > 40 and mark_ticks <= 0           # not working: scratch it
            trail_hit = self.best_mark >= 4 and giveback >= max(2.0, 0.5 * self.best_mark)

            if mark_ticks <= stop or (flow_against and mark_ticks < 1) or stale or trail_hit \
                    or abs(pos) > self.hard_pos:
                qty = abs(pos)
                if abs(pos) > self.hard_pos and not (mark_ticks <= stop or flow_against or stale or trail_hit):
                    qty = abs(pos) - self.comfort_pos
                side = "sell" if pos > 0 else "buy"
                left = qty
                while left > 0 and len(orders) < self.max_orders:
                    q = min(self.max_qty, left)
                    orders.append({"side": side, "type": "market", "qty": int(q)})
                    left -= q
                if mark_ticks <= stop:
                    self.cooldown_until = step + 5   # took a hit: stand back a moment
                self.ride_dir = 0
                return orders

        if bb is None or ba is None or ba <= bb:
            return orders

        spread_ticks = int(round((ba - bb) / tick))

        # ----- paper coming in: get on the right side of it -----
        strong_buy = flow_ratio > 0.6 and imb > 0.3 and self.flow_ema > 0
        strong_sell = flow_ratio < -0.6 and imb < -0.3 and self.flow_ema < 0
        if step >= self.cooldown_until and self.ride_dir == 0 and len(recent) >= 5:
            if strong_buy and pos < self.comfort_pos and spread_ticks <= 2:
                q = min(self.max_qty // 2 or 1, self.comfort_pos - pos)
                if q > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
                    self.ride_dir = 1
                    self.ride_until = step + 15
            elif strong_sell and pos > -self.comfort_pos and spread_ticks <= 2:
                q = min(self.max_qty // 2 or 1, self.comfort_pos + pos)
                if q > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                    self.ride_dir = -1
                    self.ride_until = step + 15
        if self.ride_dir != 0 and (step > self.ride_until or pos == 0):
            self.ride_dir = 0

        # ----- making a price: bid a tick, offer a tick -----
        if step < self.cooldown_until:
            return orders

        # Fair value leans with the size in the book and the flow.
        fair = mid + (0.35 * imb + 0.25 * flow_ratio) * 0.5 * (ba - bb)

        # Inventory lean: a local long wants to sell, so shade everything lower.
        inv = pos / float(self.comfort_pos)
        fair -= inv * max(1.0, 0.5 * spread_ticks) * tick

        if spread_ticks >= 3:
            my_bid = min(bb + tick, self._round_down(fair - tick))
            my_ask = max(ba - tick, self._round_up(fair + tick))
        elif spread_ticks == 2:
            # Improve one side only: the side the pit is leaning toward.
            if fair >= mid:
                my_bid, my_ask = bb + tick, ba
            else:
                my_bid, my_ask = bb, ba - tick
        else:
            my_bid, my_ask = bb, ba

        # Lean further when carrying inventory.
        if pos >= self.comfort_pos:
            my_bid = min(my_bid, bb - tick)
            my_ask = max(bb + tick, min(my_ask, ba))
        elif pos <= -self.comfort_pos:
            my_ask = max(my_ask, ba + tick)
            my_bid = min(ba - tick, max(my_bid, bb))

        # Don't stand in front of the paper.
        if strong_sell and pos >= 0:
            my_bid = min(my_bid, bb - 2 * tick)
        if strong_buy and pos <= 0:
            my_ask = max(my_ask, ba + 2 * tick)

        # Don't bid on a thin bid against a heavy offer (and the reverse).
        if top_aq > 3 * max(1, top_bq) and my_bid >= bb:
            my_bid = bb - tick
        if top_bq > 3 * max(1, top_aq) and my_ask <= ba:
            my_ask = ba + tick

        # Never cross.
        if my_bid >= ba:
            my_bid = ba - tick
        if my_ask <= bb:
            my_ask = bb + tick
        if my_ask <= my_bid:
            my_ask = my_bid + tick

        # Size: small, smaller on the side that adds inventory.
        base = max(1, self.max_qty // 2)
        bid_q = int(max(0, round(base * (1.0 - max(0.0, inv)))))
        ask_q = int(max(0, round(base * (1.0 + min(0.0, inv)))))
        if pos > 0:
            ask_q = min(self.max_qty, max(ask_q, min(pos, self.max_qty)))
        if pos < 0:
            bid_q = min(self.max_qty, max(bid_q, min(-pos, self.max_qty)))
        if pos + bid_q > self.hard_pos:
            bid_q = max(0, self.hard_pos - pos)
        if pos - ask_q < -self.hard_pos:
            ask_q = max(0, self.hard_pos + pos)

        # While riding paper, don't offer out the ride too cheaply.
        if self.ride_dir > 0:
            my_ask = max(my_ask, self._round_up(self.avg_cost + 3 * tick) if self.avg_cost > 0 else my_ask)
        elif self.ride_dir < 0 and self.avg_cost > 0:
            my_bid = min(my_bid, self._round_down(self.avg_cost - 3 * tick))

        if bid_q > 0 and my_bid > 0 and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit", "price": self._rt(my_bid), "qty": int(bid_q)})
        if ask_q > 0 and my_ask > 0 and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit", "price": self._rt(my_ask), "qty": int(ask_q)})

        return orders
