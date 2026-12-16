import math
import numpy as np


class Strategy:
    """
    Floor scalper, KL palm oil pit, 1990s style.
    Watch for the big houses to hit the book (a burst of one-sided volume
    that moves price), jump on with a small clip, grab a few ticks and get out.
    When the burst exhausts and volume dries up, lean the other way for the
    settle back. Small size, tight stops, short holding times, and never sit
    on a position for long. Quick in, quick out, home before the rain.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # sizing: small and often
        self.unit = min(10, self.max_qty)
        self.cap = min(30, self.max_pos)

        # history
        self.mids = []
        self.step_vol = []
        self.step_flow = []
        self.prev_tp = []
        self.prev_tv = []
        self.prev_pos = 0
        self.prev_cash = None

        # position bookkeeping
        self.avg_cost = 0.0
        self.mode = "flat"          # flat / ride / fade
        self.pending = None         # mode waiting for a fill
        self.pending_step = -1
        self.entry_step = -1
        self.cooldown_until = -1

        # burst tracking
        self.last_burst_step = -1000
        self.burst_dir = 0
        self.burst_anchor = 0.0
        self.burst_peak = 0.0
        self.burst_faded = False

    # ------------------------------------------------------------------ utils
    @staticmethod
    def _sgn(x):
        return 1 if x > 0 else (-1 if x < 0 else 0)

    def _new_trades(self, tp, tv):
        """Count trades that appeared since the last call by aligning lists."""
        prev_tp, prev_tv = self.prev_tp, self.prev_tv
        n, m = len(tp), len(prev_tp)
        if m == 0:
            return list(tv)
        max_shift = min(n, 50)
        for shift in range(0, max_shift + 1):
            # new list without its last 'shift' entries must equal tail of prev
            k = n - shift
            if k <= 0:
                return list(tv)
            if k > m:
                continue
            if tp[:k] == prev_tp[m - k:] and tv[:k] == prev_tv[m - k:]:
                if shift == 0:
                    return []
                return list(tv[k:])
        return list(tv)

    def _flatten(self, pos, orders, best_bid, best_ask):
        remaining = abs(pos)
        side = "sell" if pos > 0 else "buy"
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
        return orders

    def _rest_exit(self, pos, price, orders):
        remaining = abs(pos)
        side = "sell" if pos > 0 else "buy"
        price = round(price / self.tick) * self.tick
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "limit",
                           "price": round(price, 6), "qty": int(q)})
            remaining -= q
        return orders

    def _reset_book(self, step):
        self.mode = "flat"
        self.pending = None
        self.avg_cost = 0.0
        self.entry_step = -1
        self.cooldown_until = step + 2

    # --------------------------------------------------------------- on_tick
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0))
        best_bid = float(obs.get("best_bid", mid))
        best_ask = float(obs.get("best_ask", mid))
        spread = float(obs.get("spread", best_ask - best_bid))
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        tp = list(obs.get("trade_prices", []) or [])
        tv = list(obs.get("trade_volumes", []) or [])

        if not (mid > 0) or math.isnan(mid):
            return []

        # ---- fills -> average cost
        if self.prev_cash is None:
            self.prev_cash = cash
        dpos = pos - self.prev_pos
        if dpos != 0:
            fill_px = (self.prev_cash - cash) / dpos if dpos != 0 else mid
            if not (fill_px > 0) or abs(fill_px - mid) > 50 * max(spread, tick):
                fill_px = mid
            if self.prev_pos == 0 or self._sgn(self.prev_pos) != self._sgn(pos):
                self.avg_cost = fill_px
                self.entry_step = step
            elif abs(pos) > abs(self.prev_pos):
                self.avg_cost = (self.avg_cost * abs(self.prev_pos)
                                 + fill_px * abs(dpos)) / abs(pos)
            if self.prev_pos == 0 and pos != 0 and self.pending:
                self.mode = self.pending
                self.pending = None
        self.prev_pos = pos
        self.prev_cash = cash

        if pos == 0 and self.mode != "flat" and self.pending is None:
            self._reset_book(step)
        if self.pending is not None and step - self.pending_step > 2 and pos == 0:
            self.pending = None

        # ---- tape reading
        new = self._new_trades(tp, tv)
        self.prev_tp, self.prev_tv = tp, tv
        svol = float(sum(abs(v) for v in new))
        sflow = float(sum(new))
        self.step_vol.append(svol)
        self.step_flow.append(sflow)
        self.mids.append(mid)
        if len(self.mids) > 300:
            self.mids = self.mids[-300:]
            self.step_vol = self.step_vol[-300:]
            self.step_flow = self.step_flow[-300:]

        orders = []
        if len(self.mids) < 20:
            return orders

        vols = np.array(self.step_vol[-80:], dtype=float)
        avg_vol = max(float(vols[:-3].mean()) if len(vols) > 3 else 1.0, 1e-6)
        recent_vol = float(sum(self.step_vol[-3:])) / 3.0
        recent_flow = float(sum(self.step_flow[-3:]))
        mids_arr = np.array(self.mids[-80:], dtype=float)
        diffs = np.diff(mids_arr)
        sigma = max(float(diffs.std()) if len(diffs) > 5 else tick, tick * 0.5)
        dmid3 = mid - self.mids[-4]

        # ---- burst detection: big house hits the book
        flow_total = max(1e-9, float(sum(self.step_vol[-3:])))
        burst_now = (
            recent_vol > 2.2 * avg_vol
            and abs(recent_flow) > 0.55 * flow_total
            and self._sgn(recent_flow) == self._sgn(dmid3)
            and abs(dmid3) >= max(2 * tick, 1.5 * sigma * math.sqrt(3.0))
        )
        if burst_now:
            d = self._sgn(dmid3)
            if step - self.last_burst_step > 6 or d != self.burst_dir:
                self.burst_anchor = self.mids[-4]
                self.burst_peak = mid
                self.burst_faded = False
            self.burst_dir = d
            self.last_burst_step = step
        if self.burst_dir != 0:
            if self.burst_dir > 0:
                self.burst_peak = max(self.burst_peak, mid)
            else:
                self.burst_peak = min(self.burst_peak, mid)

        since_burst = step - self.last_burst_step
        displacement = (self.burst_peak - self.burst_anchor) * self.burst_dir
        dried_up = recent_vol < 0.6 * avg_vol

        # ---- manage open position
        if pos != 0:
            d = self._sgn(pos)
            held = step - self.entry_step if self.entry_step >= 0 else 0
            pnl_ticks = (mid - self.avg_cost) * d / tick
            exit_px_now = best_bid if d > 0 else best_ask
            real_ticks = (exit_px_now - self.avg_cost) * d / tick

            if self.mode == "ride":
                target = max(3.0, min(6.0, round(1.2 * sigma / tick)))
                stop = max(3.0, target)
                flow_turned = (self._sgn(recent_flow) == -d
                               and abs(recent_flow) > 0.5 * flow_total
                               and recent_vol > 1.2 * avg_vol)
                if (real_ticks >= target or pnl_ticks <= -stop or held >= 12
                        or flow_turned or (dried_up and held >= 4 and real_ticks >= 1)):
                    self._flatten(pos, orders, best_bid, best_ask)
                    self._reset_book(step)
                    return orders
                # add once if the burst keeps running and we're green
                if (burst_now and self.burst_dir == d and pnl_ticks >= 1
                        and abs(pos) < self.cap and spread <= 3 * tick):
                    q = min(self.unit, self.cap - abs(pos))
                    orders.append({"side": "buy" if d > 0 else "sell",
                                   "type": "market", "qty": int(q)})
                    return orders
                self._rest_exit(pos, self.avg_cost + d * target * tick, orders)
                return orders

            if self.mode == "fade":
                target = max(2.0, min(8.0, 0.5 * displacement / tick))
                stop_px = self.burst_peak + (-d) * 2 * tick  # beyond the extreme
                stopped = (mid - stop_px) * d < 0 or pnl_ticks <= -max(4.0, target)
                rekindled = burst_now and self.burst_dir == -d
                if real_ticks >= target or stopped or held >= 30 or rekindled:
                    self._flatten(pos, orders, best_bid, best_ask)
                    self._reset_book(step)
                    return orders
                self._rest_exit(pos, self.avg_cost + d * target * tick, orders)
                return orders

            # unknown state: get flat
            self._flatten(pos, orders, best_bid, best_ask)
            self._reset_book(step)
            return orders

        # ---- flat: look for the next trade
        if step < self.cooldown_until or self.pending is not None:
            return orders

        # 1) ride the burst
        if burst_now and spread <= 3 * tick:
            side = "buy" if self.burst_dir > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": int(self.unit)})
            self.pending = "ride"
            self.pending_step = step
            return orders

        # 2) fade the move once the volume dries up
        if (self.burst_dir != 0 and not self.burst_faded
                and 3 <= since_burst <= 25
                and displacement >= 3 * tick
                and dried_up):
            retained = (mid - self.burst_anchor) * self.burst_dir
            if retained >= 0.6 * displacement:
                if self.burst_dir > 0:
                    px = best_ask - tick if spread > 1.5 * tick else best_ask
                    px = max(px, best_bid + tick)
                    side = "sell"
                else:
                    px = best_bid + tick if spread > 1.5 * tick else best_bid
                    px = min(px, best_ask - tick)
                    side = "buy"
                px = round(round(px / tick) * tick, 6)
                orders.append({"side": side, "type": "limit",
                               "price": px, "qty": int(self.unit)})
                self.pending = "fade"
                self.pending_step = step
                return orders
            elif retained < 0.3 * displacement:
                # already settled without us; let it go
                self.burst_faded = True

        return orders
