import math
import numpy as np


class Strategy:
    """
    Pit local, scalping the edge. Buy the bid, sell the offer, scratch it
    when the paper turns, and hit the stop without thinking about it.
    I don't care where it's going, I care who has to get out right now.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Size: a normal clip, a normal load, and a load when someone is puking
        self.clip = self.max_qty
        self.soft_pos = int(0.4 * self.max_pos)
        self.hard_pos = int(0.8 * self.max_pos)

        # Discipline
        self.stop_ticks = 3.0      # adverse ticks on the mid, then out at market
        self.stale_steps = 25      # trade isn't working: offer it out at the inside
        self.dead_steps = 45       # still here: just get out
        self.cooldown_steps = 5    # step back after getting run over

        # Tape memory
        self.prev_tape = []
        self.net_hist = []
        self.gross_hist = []
        self.mid_hist = []
        self.flow = 0.0
        self.gross = 0.0
        self.norm = None
        self.vol = 1.0

        # Position memory
        self.last_pos = 0
        self.last_cash = None
        self.avg = None
        self.age = 0

        # Panic memory
        self.panic_dir = 0
        self.panic_age = 999
        self.panic_extreme = None

        self.cooldown = 0
        self.cool_side = 0
        self.stops_in_row = 0

    # ---------- helpers ----------

    def _px(self, p):
        return round(round(p / self.tick) * self.tick, 6)

    def _split(self, side, kind, qty, price=None):
        out = []
        qty = int(qty)
        while qty > 0 and len(out) < self.max_orders:
            q = min(qty, self.max_qty)
            o = {"side": side, "type": kind, "qty": int(q)}
            if kind == "limit":
                o["price"] = self._px(price)
            out.append(o)
            qty -= q
        return out

    def _flatten(self, pos):
        if pos > 0:
            return self._split("sell", "market", pos)
        if pos < 0:
            return self._split("buy", "market", -pos)
        return []

    def _new_prints(self, prices, vols):
        """The tape is a rolling window. Work out which prints are new."""
        tape = list(zip(prices, vols))
        prev = self.prev_tape
        self.prev_tape = tape
        if not tape:
            return []
        if not prev:
            return tape[-5:]
        n = len(prev)
        for k in range(n):
            keep = n - k
            if keep <= len(tape) and prev[k:] == tape[:keep]:
                return tape[keep:]
        return tape

    def _track_fills(self, pos, cash, mid):
        """Keep my card: average price and how long I've been in it."""
        if self.last_cash is None:
            self.last_cash = cash
            self.last_pos = pos
            if pos != 0:
                self.avg = mid
            return
        d = pos - self.last_pos
        if d != 0:
            fill = -(cash - self.last_cash) / d
            # A round trip inside one step can distort this, keep it sane
            band = 10 * self.tick
            if not math.isfinite(fill):
                fill = mid
            fill = min(max(fill, mid - band), mid + band)

            old = self.last_pos
            if pos == 0:
                if self.avg is not None:
                    pnl = (fill - self.avg) * (1 if old > 0 else -1)
                    if pnl > 0:
                        self.stops_in_row = 0
                self.avg = None
                self.age = 0
            elif old == 0 or old * pos < 0:
                self.avg = fill
                self.age = 0
            elif abs(pos) > abs(old):
                base = self.avg if self.avg is not None else mid
                self.avg = (base * abs(old) + fill * abs(d)) / abs(pos)
        if pos != 0:
            self.age += 1
            if self.avg is None:
                self.avg = mid
        self.last_pos = pos
        self.last_cash = cash

    def _read_tape(self, prints, mid):
        net = float(sum(v for _, v in prints))
        gross = float(sum(abs(v) for _, v in prints))

        self.flow = 0.75 * self.flow + 0.25 * net
        self.gross = 0.75 * self.gross + 0.25 * gross
        if self.norm is None:
            self.norm = max(gross, 1.0)
        else:
            self.norm = 0.97 * self.norm + 0.03 * gross

        if self.mid_hist:
            step_move = abs(mid - self.mid_hist[-1]) / self.tick
            self.vol = 0.95 * self.vol + 0.05 * step_move

        self.net_hist.append(net)
        self.gross_hist.append(gross)
        self.mid_hist.append(mid)
        self.net_hist = self.net_hist[-5:]
        self.gross_hist = self.gross_hist[-5:]
        self.mid_hist = self.mid_hist[-7:]
        return net, gross

    def _spot_panic(self, mid):
        """One-way paper, heavier than usual, and the price is giving way."""
        self.panic_age += 1
        if len(self.mid_hist) < 7:
            return False
        bn = sum(self.net_hist)
        bg = sum(self.gross_hist)
        move = (mid - self.mid_hist[0]) / self.tick
        heavy = bg > 1.5 * 5 * max(self.norm, 1.0)
        one_way = bg > 0 and abs(bn) > 0.6 * bg
        moved = abs(move) >= max(2.0, 2.0 * self.vol) and move * bn > 0
        if heavy and one_way and moved:
            d = 1 if bn > 0 else -1
            if d != self.panic_dir or self.panic_age > 8:
                self.panic_extreme = mid
            self.panic_dir = d
            self.panic_age = 0
            return True
        return False

    # ---------- main ----------

    def on_tick(self, obs: dict) -> list:
        pos = int(obs.get("position", 0) or 0)
        cash = float(obs.get("cash", 0.0) or 0.0)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        # No two-sided market: nobody to lean on. Get out if I can.
        if not bids or not asks:
            return self._flatten(pos)

        bid = float(bids[0][0])
        ask = float(asks[0][0])
        if not (math.isfinite(bid) and math.isfinite(ask)) or ask <= bid:
            return self._flatten(pos)

        mid = 0.5 * (bid + ask)
        spread = (ask - bid) / self.tick

        prints = self._new_prints(
            obs.get("trade_prices") or [], obs.get("trade_volumes") or []
        )
        self._track_fills(pos, cash, mid)
        net, gross = self._read_tape(prints, mid)
        panicking = self._spot_panic(mid)
        if self.cooldown > 0:
            self.cooldown -= 1

        # Who is leaning on whom: tape first, then the size showing in the book
        pressure = self.flow / self.gross if self.gross > 1e-9 else 0.0
        bq = float(sum(q for _, q in bids[:3]))
        aq = float(sum(q for _, q in asks[:3]))
        book = (bq - aq) / (bq + aq) if bq + aq > 0 else 0.0
        lean = 0.7 * pressure + 0.3 * book

        # ----- 1. Manage what I've got. Losers go first. -----
        if pos != 0 and self.avg is not None:
            side = 1 if pos > 0 else -1
            edge = side * (mid - self.avg) / self.tick

            if edge <= -self.stop_ticks:
                self.stops_in_row += 1
                self.cooldown = self.cooldown_steps
                self.cool_side = side
                return self._flatten(pos)

            # Now I'm the one who has to get out. Don't wait for the price.
            if panicking and self.panic_dir == -side and edge < 1.0:
                self.cooldown = self.cooldown_steps
                self.cool_side = side
                return self._flatten(pos)

            if self.age >= self.dead_steps:
                return self._flatten(pos)

            # Paper turned and the trade is going nowhere: scratch it
            turned = side * lean < -0.45
            if turned and edge <= 0.5 and self.age >= 3 and spread <= 2.01:
                return self._flatten(pos)

            # Stale: work it out at the inside, no new risk
            if self.age >= self.stale_steps:
                if side > 0:
                    px = ask - self.tick if spread >= 1.99 else ask
                    return self._split("sell", "limit", pos, px)
                px = bid + self.tick if spread >= 1.99 else bid
                return self._split("buy", "limit", -pos, px)

        # Trade smaller when I'm cold
        clip = self.clip
        if self.stops_in_row >= 3:
            clip = max(1, self.clip // 2)

        # ----- 2. Panic just dried up: take the other side of the last puke -----
        if self.panic_dir != 0 and self.panic_age <= 6:
            d = self.panic_dir
            if self.panic_extreme is None:
                self.panic_extreme = mid
            new_extreme = d * (mid - self.panic_extreme) > 1e-9
            if new_extreme:
                self.panic_extreme = mid
            dried_up = net * d <= 0 or abs(net) < 0.4 * self.norm
            if not panicking and dried_up and not new_extreme:
                self.panic_dir = 0
                want = -d
                room = self.hard_pos - want * pos
                qty = min(2 * clip, room)
                if qty > 0:
                    s = "buy" if want > 0 else "sell"
                    if spread <= 3.01:
                        return self._split(s, "market", qty)
                    px = bid + self.tick if want > 0 else ask - self.tick
                    return self._split(s, "limit", qty, px)

        # ----- 3. Panic on right now: get in front of it if it's cheap -----
        if panicking:
            d = self.panic_dir
            orders = []
            room = self.soft_pos - d * pos
            if room > 0 and self.cooldown == 0:
                s = "buy" if d > 0 else "sell"
                if spread <= 1.51 and d * pos <= 0:
                    orders += self._split(s, "market", min(clip, room))
                else:
                    px = bid if d > 0 else ask
                    if spread >= 1.99:
                        px += d * self.tick
                    orders += self._split(s, "limit", min(clip, room), px)
            # Feed my winners to the guys who need them, a few ticks up
            if d * pos > 0:
                s = "sell" if d > 0 else "buy"
                px = ask + self.tick if d > 0 else bid - self.tick
                orders += self._split(s, "limit", abs(pos), px)
            return orders[: self.max_orders]

        # ----- 4. Normal business: buy the bid, sell the offer -----
        buy_px, sell_px = bid, ask
        if spread >= 2.99:
            # Wide market: tighten it up and be first in line
            buy_px = bid + self.tick
            sell_px = ask - self.tick
        elif spread >= 1.99:
            # Room for one of us to step up: go with the paper, or with my exit
            if pos > 0 or (pos == 0 and lean < -0.2):
                sell_px = ask - self.tick
            elif pos < 0 or (pos == 0 and lean > 0.2):
                buy_px = bid + self.tick

        # Don't stand in front of one-way paper
        if lean < -0.5:
            buy_px -= self.tick
        elif lean > 0.5:
            sell_px += self.tick

        buy_open = 2 * clip
        sell_open = 2 * clip
        if lean < -0.3:
            buy_open = clip // 2
        elif lean > 0.3:
            sell_open = clip // 2

        # Fast market, smaller size
        if self.vol > 2.5:
            buy_open = (buy_open + 1) // 2
            sell_open = (sell_open + 1) // 2

        # Just got run over on this side: hands in pockets for a bit
        if self.cooldown > 0:
            if self.cool_side > 0:
                buy_open = 0
            elif self.cool_side < 0:
                sell_open = 0

        # Inventory limits apply to new risk only, exits always work
        if pos > 0:
            buy_qty = min(buy_open, max(0, self.soft_pos - pos))
            sell_qty = pos + (sell_open if pos <= clip else 0)
        elif pos < 0:
            sell_qty = min(sell_open, max(0, self.soft_pos + pos))
            buy_qty = -pos + (buy_open if -pos <= clip else 0)
        else:
            buy_qty = min(buy_open, self.soft_pos)
            sell_qty = min(sell_open, self.soft_pos)

        if self._px(buy_px) >= self._px(sell_px):
            buy_px, sell_px = bid, ask

        buys = self._split("buy", "limit", buy_qty, buy_px)
        sells = self._split("sell", "limit", sell_qty, sell_px)

        # The side that gets me flat goes in first
        orders = sells + buys if pos > 0 else buys + sells
        return orders[: self.max_orders]
