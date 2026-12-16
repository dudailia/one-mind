import math
import numpy as np


class Strategy:
    """
    1999, Atlanta arcade. The quotes are slow. When the bid jumps, the ask
    hasn't caught up yet -- lift it. Then hand the shares to the late buyers
    who show up a few seconds later. Never marry a position.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # market memory
        self.prev_mid = None
        self.prev_bid = None
        self.prev_ask = None
        self.vol_ema = None          # EMA of |mid change|
        self.vol_alpha = 0.05

        # book-keeping for my own fills
        self.prev_pos = 0
        self.prev_cash = None
        self.avg_cost = 0.0

        # trade management
        self.hold = 0                # steps since entry
        self.side = 0                # +1 long, -1 short, 0 flat
        self.cooldown = 0

        # knobs: fast hands, short leash
        self.jump_mult = 2.5         # jump = move > mult * typical move
        self.max_hold = 8            # steps before I bail at market
        self.scalp_hold = 2          # first steps: try to sell into late buyers at a premium
        self.clip = 20               # shares per hit
        self.stack_cap = 60          # most I'll stack on repeated jumps

    # ------------------------------------------------------------------ utils
    def _ok(self, x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x)

    def _split(self, side, typ, qty, price=None, room=None):
        orders = []
        qty = int(qty)
        if room is None:
            room = self.max_orders
        while qty > 0 and len(orders) < room:
            q = min(qty, self.max_qty)
            o = {"side": side, "type": typ, "qty": int(q)}
            if typ == "limit":
                o["price"] = round(price, 2)
            orders.append(o)
            qty -= q
        return orders

    def _update_fills(self, pos, cash):
        if self.prev_cash is None:
            self.prev_cash = cash
            self.prev_pos = pos
            return
        dpos = pos - self.prev_pos
        dcash = cash - self.prev_cash
        if dpos != 0:
            fill_px = -dcash / dpos
            if self.prev_pos == 0 or (self.prev_pos > 0) == (dpos > 0):
                # adding (or opening)
                tot = abs(self.prev_pos) + abs(dpos)
                self.avg_cost = (self.avg_cost * abs(self.prev_pos) + fill_px * abs(dpos)) / tot
            elif abs(dpos) > abs(self.prev_pos):
                # flipped through zero
                self.avg_cost = fill_px
                self.hold = 0
            # reducing: avg cost unchanged
        if pos == 0:
            self.avg_cost = 0.0
            self.side = 0
            self.hold = 0
        else:
            self.side = 1 if pos > 0 else -1
        self.prev_pos = pos
        self.prev_cash = cash

    # --------------------------------------------------------------- on_tick
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))

        self._update_fills(pos, cash)

        if not (self._ok(bid) and self._ok(ask) and self._ok(mid)) or ask <= bid:
            # no clean book: just flatten if I'm holding and there's something to hit
            return []

        spread = ask - bid
        tick = self.tick

        if self.prev_mid is None:
            self.prev_mid, self.prev_bid, self.prev_ask = mid, bid, ask
            self.vol_ema = tick
            return []

        dmid = mid - self.prev_mid
        dbid = bid - self.prev_bid
        dask = ask - self.prev_ask

        # threshold before updating vol so the jump itself doesn't hide
        thr = max(tick, self.jump_mult * self.vol_ema)
        self.vol_ema = (1 - self.vol_alpha) * self.vol_ema + self.vol_alpha * abs(dmid)
        self.vol_ema = max(self.vol_ema, 0.25 * tick)

        self.prev_mid, self.prev_bid, self.prev_ask = mid, bid, ask

        # recent tape aggression
        vols = obs.get("trade_volumes") or []
        recent = vols[-5:] if len(vols) else []
        flow = float(sum(recent)) if recent else 0.0

        # --- read the jump -------------------------------------------------
        signal = 0
        stale = False
        if dmid >= thr and dbid >= tick:
            signal = 1
            # bid ran but the ask is lagging -> stale offer to lift
            stale = dask < dbid - 0.5 * tick
        elif dmid <= -thr and dask <= -tick:
            signal = -1
            stale = dbid > dask + 0.5 * tick

        # tape must not be screaming the other way
        if signal == 1 and flow < 0 and not stale:
            signal = 0
        if signal == -1 and flow > 0 and not stale:
            signal = 0

        # spread too wide relative to the move = no edge crossing it
        if signal != 0 and spread > max(3 * tick, 1.5 * abs(dmid)) and not stale:
            signal = 0

        orders = []
        if self.cooldown > 0:
            self.cooldown -= 1

        # --- holding: get out, fast ----------------------------------------
        if pos != 0:
            self.hold += 1
            s = self.side
            adverse = (mid - self.avg_cost) * s
            stop = max(2 * tick, 3.0 * self.vol_ema, spread)

            # jump against me: dump and flip
            if signal == -s:
                orders += self._split("sell" if s > 0 else "buy", "market", abs(pos))
                self.cooldown = 0
                # flip into the new jump
                room = self.max_orders - len(orders)
                if room > 0:
                    q = min(self.clip if not stale else self.clip + 10, self.max_pos)
                    orders += self._split("buy" if signal > 0 else "sell", "market", q, room=room)
                return orders

            # same-direction jump again: stack a bit if room
            if signal == s and self.cooldown == 0 and abs(pos) < self.stack_cap:
                q = min(self.clip // 2 if not stale else self.clip, self.stack_cap - abs(pos))
                if q > 0:
                    orders += self._split("buy" if s > 0 else "sell", "market", q)
                    self.hold = 0
                    self.cooldown = 1
                return orders

            # stop or time out: market out
            if adverse <= -stop or self.hold >= self.max_hold:
                orders += self._split("sell" if s > 0 else "buy", "market", abs(pos))
                self.cooldown = 2
                return orders

            # otherwise: offer to the late crowd
            if s > 0:
                if self.hold <= self.scalp_hold:
                    px = max(ask, self.avg_cost + tick)
                    if spread > tick:
                        px = max(ask - tick, self.avg_cost + tick)
                else:
                    # tighten: join inside or just above bid
                    px = max(bid + tick, ask - tick) if spread > tick else ask
                px = max(px, bid + tick)
                orders += self._split("sell", "limit", abs(pos), price=px)
            else:
                if self.hold <= self.scalp_hold:
                    px = min(bid, self.avg_cost - tick)
                    if spread > tick:
                        px = min(bid + tick, self.avg_cost - tick)
                else:
                    px = min(ask - tick, bid + tick) if spread > tick else bid
                px = min(px, ask - tick)
                orders += self._split("buy", "limit", abs(pos), price=px)
            return orders

        # --- flat: wait for the jump, then hit the stale side --------------
        if signal != 0 and self.cooldown == 0:
            q = self.clip + (10 if stale else 0)
            q = min(q, self.max_pos)
            if signal > 0:
                orders += self._split("buy", "market", q)
            else:
                orders += self._split("sell", "market", q)
            self.hold = 0
        return orders
