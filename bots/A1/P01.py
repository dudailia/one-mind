import math
import numpy as np


class Strategy:
    """
    Chicago pit local, 1998, translated to an electronic book.

    How the local trades:
    - Buy the bid, sell the offer, and take the edge. Make the market in small size.
    - Read the paper. When order flow leans hard one way, step aside or go with it.
      Never stand in front of size.
    - Get in and out in seconds. Take a tick, scratch the trade, or cut it.
      Don't hold and hope.
    - Hard stop at a few ticks against you. Never let a loser run.
    - After a string of losers, walk out of the pit for a minute and reset.
    - Stay small. A local's inventory is a liability, not a position.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Local's personal limits (well inside the exchange limits)
        self.soft_cap = min(40, self.max_pos)
        self.base_size = min(5, self.max_q)
        self.stop_ticks = 3          # cut at 3 ticks against
        self.max_hold = 30           # steps; scalper doesn't marry a position
        self.scratch_after = 8       # steps; after this, settle for a scratch

        # Book-keeping
        self.prev_pos = 0
        self.prev_cash = None
        self.avg = 0.0
        self.hold = 0
        self.loss_streak = 0
        self.cooldown = 0

    # ------------------------------------------------------------------ utils
    def _px(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _up(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, 2)

    def _down(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, 2)

    def _update_fills(self, pos, cash, mid, spread):
        if self.prev_cash is None:
            self.prev_cash = cash
            self.prev_pos = pos
            return
        dpos = pos - self.prev_pos
        dcash = cash - self.prev_cash
        prev = self.prev_pos
        if dpos != 0:
            fill = -dcash / dpos if dpos != 0 else mid
            band = max(5 * spread, 20 * self.tick)
            if not np.isfinite(fill) or abs(fill - mid) > band:
                fill = mid
            if prev == 0 or (prev > 0 and dpos > 0) or (prev < 0 and dpos < 0):
                # Opening or adding
                tot = abs(prev) + abs(dpos)
                self.avg = (self.avg * abs(prev) + fill * abs(dpos)) / tot
                if prev == 0:
                    self.hold = 0
            else:
                # Reducing, flattening, or flipping
                closed = min(abs(dpos), abs(prev))
                realized = (fill - self.avg) * closed * (1 if prev > 0 else -1)
                if realized < -1e-9:
                    self.loss_streak += 1
                elif realized > 1e-9:
                    self.loss_streak = 0
                if self.loss_streak >= 3:
                    self.cooldown = 20      # walk off the floor, reset
                    self.loss_streak = 0
                if pos == 0:
                    self.avg = 0.0
                    self.hold = 0
                elif (prev > 0) != (pos > 0):
                    self.avg = fill
                    self.hold = 0
        self.prev_pos = pos
        self.prev_cash = cash

    # --------------------------------------------------------------- on_tick
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")

        if bb is None or ba is None or mid is None:
            self.prev_pos = pos
            self.prev_cash = cash
            return []
        bb = float(bb)
        ba = float(ba)
        mid = float(mid)
        if not (np.isfinite(bb) and np.isfinite(ba)) or bb <= 0 or ba <= 0 or ba <= bb:
            self.prev_pos = pos
            self.prev_cash = cash
            return []
        spread = ba - bb
        t = self.tick

        self._update_fills(pos, cash, mid, spread)
        if pos != 0:
            self.hold += 1
        if self.cooldown > 0:
            self.cooldown -= 1

        # ---- Read the paper: recent aggressor flow ----
        vols = obs.get("trade_volumes") or []
        recent = vols[-15:]
        flow = 0.0
        if recent:
            arr = np.asarray(recent, dtype=float)
            den = np.sum(np.abs(arr))
            if den > 0:
                flow = float(np.sum(arr) / den)
        # Very latest prints get extra weight (what's hitting the pit right now)
        last = vols[-4:]
        hot = 0.0
        if last:
            arr = np.asarray(last, dtype=float)
            den = np.sum(np.abs(arr))
            if den > 0:
                hot = float(np.sum(arr) / den)

        # ---- Book: who is standing where ----
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = sum(float(q) for _, q in bids[:3]) if bids else 0.0
        aq = sum(float(q) for _, q in asks[:3]) if asks else 0.0
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        signal = 0.45 * flow + 0.25 * hot + 0.30 * imb
        orders = []

        # ================= HOLDING A POSITION: get out =================
        if pos != 0:
            long_ = pos > 0
            adverse = ((self.avg - bb) / t) if long_ else ((ba - self.avg) / t)
            against = (long_ and signal < -0.6) or ((not long_) and signal > 0.6)

            # Hard exit: stop, stale, or paper coming at us. Hit it, don't argue.
            if adverse >= self.stop_ticks or self.hold >= self.max_hold or (against and adverse >= 1):
                remaining = abs(pos)
                side = "sell" if long_ else "buy"
                while remaining > 0 and len(orders) < self.max_orders:
                    q = min(self.max_q, remaining)
                    orders.append({"side": side, "type": "market", "qty": q})
                    remaining -= q
                return orders

            # Working the exit: take the edge, or settle for a scratch
            qty_out = min(abs(pos), self.max_q)
            if long_:
                if self.hold < self.scratch_after and not against:
                    px = max(self._up(self.avg + t), self._px(ba - t) if spread > t else ba)
                else:
                    px = max(self._up(self.avg), self._px(bb + t))
                px = max(px, self._px(bb + t))
                orders.append({"side": "sell", "type": "limit", "price": px, "qty": qty_out})
                # If more than one clip, offer the rest one tick higher
                rest = abs(pos) - qty_out
                if rest > 0 and len(orders) < self.max_orders:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._px(px + t), "qty": min(rest, self.max_q)})
                # Scale in only on a winner with paper behind us
                if adverse <= 0 and signal > 0.3 and pos < self.soft_cap and self.cooldown == 0:
                    q = min(self.base_size, self.soft_cap - pos)
                    if q > 0:
                        orders.append({"side": "buy", "type": "limit", "price": self._px(bb), "qty": q})
            else:
                if self.hold < self.scratch_after and not against:
                    px = min(self._down(self.avg - t), self._px(bb + t) if spread > t else bb)
                else:
                    px = min(self._down(self.avg), self._px(ba - t))
                px = min(px, self._px(ba - t))
                orders.append({"side": "buy", "type": "limit", "price": px, "qty": qty_out})
                rest = abs(pos) - qty_out
                if rest > 0 and len(orders) < self.max_orders:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._px(px - t), "qty": min(rest, self.max_q)})
                if adverse <= 0 and signal < -0.3 and -pos < self.soft_cap and self.cooldown == 0:
                    q = min(self.base_size, self.soft_cap + pos)
                    if q > 0:
                        orders.append({"side": "sell", "type": "limit", "price": self._px(ba), "qty": q})
            return orders[: self.max_orders]

        # ================= FLAT: make the market =================
        if self.cooldown > 0:
            return []

        spread_ticks = int(round(spread / t))

        # Paper ripping one way: go with it, small, by taking the offer/bid
        if signal > 0.75 and hot > 0.5:
            return [{"side": "buy", "type": "limit", "price": self._px(ba), "qty": min(3, self.max_q)}]
        if signal < -0.75 and hot < -0.5:
            return [{"side": "sell", "type": "limit", "price": self._px(bb), "qty": min(3, self.max_q)}]

        # Where to stand: join at a one-tick market, step in front when there's room
        if spread_ticks >= 3:
            bid_px = self._px(bb + t)
            ask_px = self._px(ba - t)
        elif spread_ticks == 2:
            # Step in on the side the paper favors only
            if signal >= 0:
                bid_px, ask_px = self._px(bb + t), self._px(ba)
            else:
                bid_px, ask_px = self._px(bb), self._px(ba - t)
        else:
            bid_px, ask_px = self._px(bb), self._px(ba)

        if ask_px <= bid_px:
            bid_px, ask_px = self._px(bb), self._px(ba)

        bid_q = self.base_size
        ask_q = self.base_size
        # Lean with the flow: bigger on the favored side, step off the other
        if signal > 0.35:
            bid_q = min(self.max_q, self.base_size + 3)
            ask_q = 0 if signal > 0.55 else max(1, self.base_size - 3)
        elif signal < -0.35:
            ask_q = min(self.max_q, self.base_size + 3)
            bid_q = 0 if signal < -0.55 else max(1, self.base_size - 3)

        if bid_q > 0:
            orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": int(bid_q)})
        if ask_q > 0:
            orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": int(ask_q)})
        return orders[: self.max_orders]
