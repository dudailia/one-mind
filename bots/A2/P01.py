import math
import numpy as np


class Strategy:
    """
    Pit local, 1998. Stand where the paper flows, read who has to get out.

    - Normally: lean on the bid and the offer, small size, and step inside a wide spread.
    - When one side is dumping paper through the book (a one-sided burst, sweeping levels),
      don't stand in front of the freight train. Back off and wait.
    - When that burst runs out of gas (the next print is smaller, the book refills),
      take the panicked side's paper in size and sell it back a tick or two higher.
    - Losers get cut within a few ticks. Nothing is held for long: time stops, then a hard flatten.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = max(1, int(params.get("max_order_qty", 10)))
        self.max_orders = max(1, int(params.get("max_orders_per_tick", 10)))
        self.soft_cap = max(1, int(self.max_pos * 0.8))

        self.prev_trades = []
        self.last_pos = 0
        self.last_cash = None
        self.avg = None
        self.entry_step = 0

        self.flow_fast = 0.0
        self.activity = 1.0
        self.burst_peak = 0.0
        self.mids = []

        self.stop_ticks = 3
        self.take_ticks = 2
        self.hold_soft = 25
        self.hold_hard = 60
        self.panic_thr = 1.5
        self.base_qty = 3

        self.cool_buy = 0
        self.cool_sell = 0

    # ------------------------------------------------------------------ helpers
    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        self.prev_trades = cur
        if not prev:
            return []
        n, m = len(prev), len(cur)
        for k in range(0, n + 1):
            ov = n - k
            if ov > m:
                continue
            if prev[k:] == cur[:ov]:
                return cur[ov:]
        return cur

    def _update_fills(self, obs, pos, cash, mid):
        if self.last_cash is None:
            self.last_cash = cash
            self.last_pos = pos
            if pos != 0:
                self.avg = mid
                self.entry_step = obs.get("step", 0)
            return
        dpos = pos - self.last_pos
        dcash = cash - self.last_cash
        step = obs.get("step", 0)
        if dpos != 0:
            px = -dcash / dpos
            if not math.isfinite(px) or abs(px - mid) > 50 * self.tick:
                px = mid
            prev = self.last_pos
            if pos == 0:
                self.avg = None
            elif prev == 0 or (prev > 0) != (pos > 0):
                self.avg = px
                self.entry_step = step
            elif abs(pos) > abs(prev):
                base = self.avg if self.avg is not None else px
                self.avg = (base * abs(prev) + px * abs(dpos)) / abs(pos)
            # reducing: avg unchanged
        if pos == 0:
            self.avg = None
        elif self.avg is None:
            self.avg = mid
            self.entry_step = step
        self.last_pos = pos
        self.last_cash = cash

    def _emit(self, orders, side, otype, qty, price=None):
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_qty)
            o = {"side": side, "type": otype, "qty": int(q)}
            if otype == "limit":
                o["price"] = float(price)
            orders.append(o)
            qty -= q

    # ------------------------------------------------------------------ main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        t = self.tick
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        step = int(obs.get("step", 0))

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if bids:
            bb = float(bids[0][0])
        if asks:
            ba = float(asks[0][0])
        if mid is None or not math.isfinite(float(mid)):
            if bb and ba:
                mid = 0.5 * (bb + ba)
            else:
                return []
        mid = float(mid)
        if not bb or not math.isfinite(bb):
            bb = mid - t
        if not ba or not math.isfinite(ba):
            ba = mid + t
        if ba <= bb:
            ba = bb + t
        spread_ticks = int(round((ba - bb) / t))

        self._update_fills(obs, pos, cash, mid)

        # --- read the flow: who is hitting, how hard, how deep
        new = self._new_trades(list(obs.get("trade_prices") or []),
                               list(obs.get("trade_volumes") or []))
        s_now = float(sum(v for _, v in new)) if new else 0.0
        a_now = float(sum(abs(v) for _, v in new)) if new else 0.0
        sweep = 0.0
        if len(new) >= 2:
            ps = [p for p, _ in new]
            sweep = (max(ps) - min(ps)) / t

        self.flow_fast = 0.6 * self.flow_fast + 0.4 * s_now
        self.activity = 0.95 * self.activity + 0.05 * max(a_now, 0.0)
        act = max(self.activity, 1.0)

        if self.burst_peak * self.flow_fast < 0:
            self.burst_peak = 0.0
        if abs(s_now) > abs(self.burst_peak) and s_now * self.flow_fast >= 0:
            self.burst_peak = s_now
        else:
            self.burst_peak *= 0.9

        sgn = 1.0 if self.flow_fast > 0 else (-1.0 if self.flow_fast < 0 else 0.0)
        urgency = self.flow_fast / act + 0.3 * min(sweep, 5.0) * sgn

        self.mids.append(mid)
        if len(self.mids) > 12:
            self.mids.pop(0)
        vel = (mid - self.mids[0]) / t if len(self.mids) > 1 else 0.0

        bq = float(sum(q for _, q in bids[:3])) if bids else 0.0
        aq = float(sum(q for _, q in asks[:3])) if asks else 0.0
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        seller_panic = urgency < -self.panic_thr
        buyer_panic = urgency > self.panic_thr
        peak = abs(self.burst_peak)
        sellers_done = (self.flow_fast < 0 and urgency < -0.8 * self.panic_thr
                        and (s_now > -0.5 * peak or s_now > 0) and imb > -0.35)
        buyers_done = (self.flow_fast > 0 and urgency > 0.8 * self.panic_thr
                       and (s_now < 0.5 * peak or s_now < 0) and imb < 0.35)

        if self.cool_buy > 0:
            self.cool_buy -= 1
        if self.cool_sell > 0:
            self.cool_sell -= 1

        orders = []

        # --- risk first: who has to get out right now? make sure it isn't us
        pnl_ticks = 0.0
        held = step - self.entry_step
        if pos != 0 and self.avg is not None:
            if pos > 0:
                pnl_ticks = (bb - self.avg) / t
            else:
                pnl_ticks = (self.avg - ba) / t

            out = False
            if pnl_ticks <= -self.stop_ticks:
                out = True
                if pos > 0:
                    self.cool_buy = 6
                else:
                    self.cool_sell = 6
            elif held >= self.hold_hard:
                out = True
            elif held >= self.hold_soft and pnl_ticks <= 0:
                out = True
            elif pnl_ticks >= self.take_ticks + 1:
                out = True
            elif pos > 0 and seller_panic and not sellers_done and pnl_ticks <= 0 and urgency < -2 * self.panic_thr:
                out = True  # second wave coming: don't be the one stuck holding it
            elif pos < 0 and buyer_panic and not buyers_done and pnl_ticks <= 0 and urgency > 2 * self.panic_thr:
                out = True

            if out:
                self._emit(orders, "sell" if pos > 0 else "buy", "market", abs(pos))
                return orders

        # --- quoting: buy the bid, sell the offer
        bid_px = bb
        ask_px = ba
        if spread_ticks >= 2:
            bid_px = bb + t
            ask_px = ba - t
            if ask_px <= bid_px:
                ask_px = bid_px + t

        buy_qty = self.base_qty
        sell_qty = self.base_qty

        if seller_panic or sellers_done:
            if sellers_done:
                buy_qty = 20 if vel < -2 else 12
                bid_px = bb if spread_ticks < 2 else bb + t
            else:
                bid_px = bb - 2 * t
                buy_qty = 5
            sell_qty = self.base_qty
        elif buyer_panic or buyers_done:
            if buyers_done:
                sell_qty = 20 if vel > 2 else 12
                ask_px = ba if spread_ticks < 2 else ba - t
            else:
                ask_px = ba + 2 * t
                sell_qty = 5
            buy_qty = self.base_qty
        else:
            if spread_ticks <= 1:
                if imb < -0.5:
                    bid_px = bb - t
                if imb > 0.5:
                    ask_px = ba + t

        # inventory handling: never average a loser, skew size by inventory
        if pos > 0:
            if pnl_ticks < 0:
                buy_qty = 0
            buy_qty = int(buy_qty * max(0.0, 1.0 - pos / float(self.soft_cap)))
            target = self.avg + t if self.avg is not None else ask_px
            exit_px = max(ask_px, target)
            if pnl_ticks >= 1:
                exit_px = max(ba if spread_ticks < 2 else ba - t, bb + t)
            ask_px = exit_px
            sell_qty = pos + (self.base_qty if not (seller_panic or sellers_done) else 0)
        elif pos < 0:
            if pnl_ticks < 0:
                sell_qty = 0
            sell_qty = int(sell_qty * max(0.0, 1.0 - (-pos) / float(self.soft_cap)))
            target = self.avg - t if self.avg is not None else bid_px
            exit_px = min(bid_px, target)
            if pnl_ticks >= 1:
                exit_px = min(bb if spread_ticks < 2 else bb + t, ba - t)
            bid_px = exit_px
            buy_qty = -pos + (self.base_qty if not (buyer_panic or buyers_done) else 0)

        if self.cool_buy > 0 and pos >= 0:
            buy_qty = 0
        if self.cool_sell > 0 and pos <= 0:
            sell_qty = 0

        buy_room = max(0, self.soft_cap - pos) if pos >= 0 else max(0, self.soft_cap - pos)
        sell_room = max(0, self.soft_cap + pos) if pos <= 0 else max(0, self.soft_cap + pos)
        buy_qty = max(0, min(int(buy_qty), buy_room, self.max_pos - pos))
        sell_qty = max(0, min(int(sell_qty), sell_room, self.max_pos + pos))

        # stay passive: a local makes the market, never pays through it to get in
        bid_px = self._rp(min(bid_px, ba - t))
        ask_px = self._rp(max(ask_px, bb + t))
        if ask_px <= bid_px:
            ask_px = self._rp(bid_px + t)

        # exits go first so they never get crowded out of the order budget
        if pos > 0:
            self._emit(orders, "sell", "limit", sell_qty, ask_px)
            if bid_px > 0:
                self._emit(orders, "buy", "limit", buy_qty, bid_px)
        else:
            if bid_px > 0:
                self._emit(orders, "buy", "limit", buy_qty, bid_px)
            self._emit(orders, "sell", "limit", sell_qty, ask_px)

        return orders
