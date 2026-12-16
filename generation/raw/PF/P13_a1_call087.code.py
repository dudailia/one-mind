import math
import numpy as np


class Strategy:
    """
    Moscow OTC, 1994. Prices mean nothing until they move hard; when they do,
    somebody knows something. Notice it, jump on immediately, grab the money
    and run before the insider dumps on you. Any position can go to zero,
    so it doesn't matter how big it is, only how fast you get out.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.hist_len = 200

        # "sharp move" detection
        self.fast_win = 5          # look-back for the jolt
        self.vol_win = 60          # what counts as normal noise
        self.jolt_k = 2.2          # jolt must be this many sigmas
        self.flow_win = 15         # recent trades to check who is pushing

        # trade management
        self.entry_price = None
        self.entry_step = None
        self.side = 0              # +1 long, -1 short, 0 flat
        self.peak = None           # best favourable price since entry
        self.max_hold = 25         # a few "days"; insiders don't wait forever
        self.cooldown_until = -1

    # ------------------------------------------------------------------ utils
    def _vol(self):
        n = len(self.mids)
        if n < 12:
            return None
        arr = np.asarray(self.mids[-min(n, self.vol_win + 1):], dtype=float)
        d = np.diff(arr)
        if d.size < 5:
            return None
        s = float(np.std(d))
        if not math.isfinite(s):
            return None
        return max(s, self.tick * 0.5)

    def _flow(self, vols):
        if not vols:
            return 0.0
        v = np.asarray(vols[-self.flow_win:], dtype=float)
        tot = float(np.sum(np.abs(v)))
        if tot <= 0:
            return 0.0
        return float(np.sum(v)) / tot  # -1 .. +1

    def _market(self, side, qty, position):
        orders = []
        remaining = int(qty)
        pos = position
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            if side == "buy":
                q = min(q, self.max_pos - pos)
            else:
                q = min(q, self.max_pos + pos)
            if q <= 0:
                break
            orders.append({"side": side, "type": "market", "qty": int(q)})
            pos += q if side == "buy" else -q
            remaining -= q
        return orders

    def _flatten(self, position):
        if position > 0:
            return self._market("sell", position, position)
        if position < 0:
            return self._market("buy", -position, position)
        return []

    def _reset(self, step, cooldown):
        self.entry_price = None
        self.entry_step = None
        self.side = 0
        self.peak = None
        self.cooldown_until = step + cooldown

    # --------------------------------------------------------------- main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        step = int(obs.get("step", 0))
        position = int(obs.get("position", 0))
        mid = obs.get("mid", None)
        bb = obs.get("best_bid", None)
        ba = obs.get("best_ask", None)

        if mid is None or not math.isfinite(float(mid)) or float(mid) <= 0:
            tp = obs.get("trade_prices") or []
            if tp:
                mid = float(tp[-1])
            else:
                return []
        mid = float(mid)

        self.mids.append(mid)
        if len(self.mids) > self.hist_len:
            self.mids = self.mids[-self.hist_len:]

        vol = self._vol()
        if vol is None:
            return []

        flow = self._flow(obs.get("trade_volumes") or [])

        # size of the recent jolt
        n = len(self.mids)
        k = min(self.fast_win, n - 1)
        jolt = self.mids[-1] - self.mids[-1 - k]
        jolt_sig = jolt / (vol * math.sqrt(k))
        last_move = self.mids[-1] - self.mids[-2]

        # sync internal state with actual position
        if position == 0 and self.side != 0:
            self._reset(step, 2)
        if position != 0 and self.side == 0:
            self.side = 1 if position > 0 else -1
            self.entry_price = mid
            self.entry_step = step
            self.peak = mid

        # ---------------------------------------------- in a trade: get paid, get out
        if self.side != 0 and self.entry_price is not None:
            if self.side > 0:
                self.peak = max(self.peak, mid)
            else:
                self.peak = min(self.peak, mid)

            pnl_px = (mid - self.entry_price) * self.side
            giveback = (self.peak - mid) * self.side
            held = step - self.entry_step

            take_profit = pnl_px >= 3.0 * vol * math.sqrt(max(held, 1)) and pnl_px > 2 * self.tick
            quick_grab = pnl_px > 0 and giveback >= max(1.5 * vol, 2 * self.tick) and \
                (self.peak - self.entry_price) * self.side > 2.0 * vol
            stop = pnl_px <= -max(3.0 * vol, 3 * self.tick)
            insiders_left = held >= 3 and flow * self.side < -0.4 and last_move * self.side < 0
            stale = held >= self.max_hold

            # opposite jolt: someone else knows something now
            reversal = jolt_sig * self.side < -self.jolt_k and flow * self.side < 0

            if take_profit or quick_grab or stop or insiders_left or stale or reversal:
                orders = self._flatten(position)
                if reversal and not stale:
                    # flip: join the new insider immediately
                    new_side = -self.side
                    side_str = "buy" if new_side > 0 else "sell"
                    # after flattening position is 0 conceptually
                    flip = self._market(side_str, self.max_pos, 0)
                    room = self.max_orders - len(orders)
                    orders += flip[:max(room, 0)]
                    self.side = new_side
                    self.entry_price = mid
                    self.entry_step = step
                    self.peak = mid
                    self.cooldown_until = -1
                else:
                    self._reset(step, 3)
                return orders

            # still running with the insider: top up if the move keeps screaming
            if jolt_sig * self.side > self.jolt_k and flow * self.side > 0.2 and \
                    abs(position) < self.max_pos:
                side_str = "buy" if self.side > 0 else "sell"
                return self._market(side_str, self.max_pos - abs(position), position)
            return []

        # ---------------------------------------------- flat: watch for someone who knows
        if step < self.cooldown_until:
            return []

        # thin, junk book: still play, but require the spread not to eat everything
        spread = obs.get("spread", None)
        if spread is not None and math.isfinite(float(spread)) and float(spread) > 6 * vol + 5 * self.tick:
            return []

        direction = 0
        if jolt_sig > self.jolt_k and flow > 0.25 and last_move >= 0:
            direction = 1
        elif jolt_sig < -self.jolt_k and flow < -0.25 and last_move <= 0:
            direction = -1

        if direction == 0:
            return []

        # reckless: it all could go to zero anyway, so go in with everything
        side_str = "buy" if direction > 0 else "sell"
        orders = self._market(side_str, self.max_pos, position)
        if orders:
            self.side = direction
            self.entry_price = mid
            self.entry_step = step
            self.peak = mid
        return orders
