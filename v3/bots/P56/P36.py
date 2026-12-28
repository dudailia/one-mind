import math
import numpy as np


class Strategy:
    """
    FLSH combo bot v7 (EMA cross + RSI + my own "pressure" indicator)
    Ported from my Warsaw minute-bar script: 1 step = 1 bar here.
    Params are the best set from the grid search. Backtest says it works.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # --- tuned parameters (grid search winners, don't touch) ---
        self.n_fast = 9
        self.n_slow = 26
        self.n_rsi = 14
        self.rsi_low = 29.0
        self.rsi_high = 71.0
        self.w_cross = 0.55
        self.w_rsi = 0.30
        self.w_press = 0.15
        self.enter_th = 0.38
        self.exit_th = 0.05
        self.stop_mult = 5.0
        self.take_mult = 8.0
        self.max_hold = 150
        self.cooldown_len = 12
        self.warmup = 30

        # small account: never use the full limit
        self.base_size = max(1, int(0.3 * self.max_pos))
        self.big_size = max(1, int(0.6 * self.max_pos))

        # --- indicator state ---
        self.n = 0
        self.last_mid = None
        self.fast = None
        self.slow = None
        self.avg_gain = 0.0
        self.avg_loss = 0.0
        self.vol = self.tick
        self.prev_sign = 0
        self.since_cross = 10 ** 6

        # --- trade state ---
        self.last_pos = 0
        self.last_cash = None
        self.entry = None
        self.hold = 0
        self.cooldown = 0
        self.target = 0

    # ---------------- indicators ----------------
    def _update_indicators(self, mid):
        self.n += 1
        if self.last_mid is None:
            self.last_mid = mid
            self.fast = mid
            self.slow = mid
            return

        change = mid - self.last_mid
        self.last_mid = mid

        self.fast += (mid - self.fast) * 2.0 / (self.n_fast + 1)
        self.slow += (mid - self.slow) * 2.0 / (self.n_slow + 1)

        # Wilder smoothing, like in the textbook
        a = 1.0 / self.n_rsi
        self.avg_gain += (max(change, 0.0) - self.avg_gain) * a
        self.avg_loss += (max(-change, 0.0) - self.avg_loss) * a

        # ATR-like: average absolute move per step
        self.vol += (abs(change) - self.vol) * 0.05

        diff = self.fast - self.slow
        sign = 1 if diff > 0 else (-1 if diff < 0 else 0)
        self.since_cross += 1
        if sign != 0 and sign != self.prev_sign:
            self.since_cross = 0
            self.prev_sign = sign

    def _rsi(self):
        total = self.avg_gain + self.avg_loss
        if total < 1e-9:
            return 50.0
        return 100.0 * self.avg_gain / total

    def _pressure(self, obs):
        """Home-made: recent signed volume mixed with book imbalance, -1..1"""
        flow = 0.0
        vols = obs.get("trade_volumes") or []
        if len(vols) > 0:
            v = np.asarray(vols[-20:], dtype=float)
            total = float(np.sum(np.abs(v)))
            if total > 0:
                flow = float(np.sum(v)) / total

        bid_q = sum(float(l[1]) for l in (obs.get("bids") or [])[:3])
        ask_q = sum(float(l[1]) for l in (obs.get("asks") or [])[:3])
        imb = 0.0
        if bid_q + ask_q > 0:
            imb = (bid_q - ask_q) / (bid_q + ask_q)
        return 0.5 * flow + 0.5 * imb

    def _score(self, obs, rsi):
        unit = max(self.vol, 0.5 * self.tick)
        cross = math.tanh((self.fast - self.slow) / (2.5 * unit))

        if rsi <= self.rsi_low:
            osc = min(1.0, 0.5 + (self.rsi_low - rsi) / 20.0)
        elif rsi >= self.rsi_high:
            osc = -min(1.0, 0.5 + (rsi - self.rsi_high) / 20.0)
        else:
            osc = 0.0

        return (self.w_cross * cross
                + self.w_rsi * osc
                + self.w_press * self._pressure(obs))

    # ---------------- bookkeeping ----------------
    def _track_position(self, pos, cash, mid):
        if self.last_cash is None:
            self.last_cash = cash
            self.last_pos = pos
            if pos != 0:
                self.entry = mid
            return

        d = pos - self.last_pos
        if d != 0:
            fill = -(cash - self.last_cash) / d
            if not math.isfinite(fill) or abs(fill - mid) > 0.2 * abs(mid):
                fill = mid
            if pos == 0:
                self.entry = None
                self.hold = 0
            elif self.last_pos == 0 or self.last_pos * pos < 0:
                self.entry = fill
                self.hold = 0
            elif abs(pos) > abs(self.last_pos) and self.entry is not None:
                self.entry = (self.entry * abs(self.last_pos)
                              + fill * abs(d)) / abs(pos)

        if pos != 0:
            self.hold += 1
        self.last_pos = pos
        self.last_cash = cash

    # ---------------- execution ----------------
    def _send(self, delta, bid, ask, urgent, max_child):
        orders = []
        if delta == 0:
            return orders
        side = "buy" if delta > 0 else "sell"
        left = abs(int(delta))
        spread = ask - bid

        if urgent:
            # marketable limit, one tick through, so I don't get a crazy fill
            price = ask + self.tick if side == "buy" else bid - self.tick
        elif spread > 1.5 * self.tick:
            # step in front of the queue
            price = bid + self.tick if side == "buy" else ask - self.tick
        else:
            price = bid if side == "buy" else ask
        price = max(self.tick, round(round(price / self.tick) * self.tick, 6))

        while left > 0 and len(orders) < min(max_child, self.max_orders):
            q = min(left, self.max_qty)
            orders.append({"side": side, "type": "limit",
                           "price": price, "qty": int(q)})
            left -= q
        return orders

    # ---------------- main loop ----------------
    def on_tick(self, obs: dict) -> list[dict]:
        mid = obs.get("mid")
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        if mid is None or bid is None or ask is None:
            return []
        mid, bid, ask = float(mid), float(bid), float(ask)
        if not (math.isfinite(mid) and math.isfinite(bid)
                and math.isfinite(ask)) or bid <= 0 or ask <= bid:
            return []

        pos = int(obs.get("position", 0) or 0)
        cash = float(obs.get("cash", 0.0) or 0.0)

        self._update_indicators(mid)
        self._track_position(pos, cash, mid)

        if self.n < self.warmup:
            return []
        if self.cooldown > 0:
            self.cooldown -= 1

        spread = ask - bid
        unit = max(self.vol, 0.5 * self.tick)

        # 1) risk first: stop loss, take profit, time stop
        if pos != 0 and self.entry is not None:
            direction = 1 if pos > 0 else -1
            pnl = (mid - self.entry) * direction
            stop = max(self.stop_mult * unit, 2.0 * spread, 4 * self.tick)
            take = max(self.take_mult * unit, 3.0 * spread, 6 * self.tick)

            if pnl <= -stop:
                self.target = 0
                self.cooldown = self.cooldown_len
                return self._send(-pos, bid, ask, True, 10)
            if pnl >= take:
                self.target = 0
                self.cooldown = self.cooldown_len // 2
                return self._send(-pos, bid, ask, False, 4)
            if self.hold > self.max_hold and pnl <= 0:
                self.target = 0
                self.cooldown = self.cooldown_len // 2
                return self._send(-pos, bid, ask, False, 4)

        # 2) after an exit: finish closing, no new entries
        if self.cooldown > 0:
            self.target = 0
            return self._send(-pos, bid, ask, False, 4)

        # 3) signal
        rsi = self._rsi()
        score = self._score(obs, rsi)

        if score >= self.enter_th and rsi < self.rsi_high:
            size = self.big_size if score > 1.4 * self.enter_th else self.base_size
            self.target = max(size, self.target)
        elif score <= -self.enter_th and rsi > self.rsi_low:
            size = self.big_size if score < -1.4 * self.enter_th else self.base_size
            self.target = min(-size, self.target)
        elif self.target > 0 and score < self.exit_th:
            self.target = 0
        elif self.target < 0 and score > -self.exit_th:
            self.target = 0

        delta = self.target - pos
        if delta == 0:
            return []

        # 4) execution: pay the spread only on a fresh cross or a reversal
        fresh = self.since_cross <= 4 and self.target != 0
        flipping = pos * self.target < 0
        cheap = spread <= max(2.0 * self.tick, 1.5 * unit) + 1e-9
        urgent = (fresh or flipping) and cheap

        return self._send(delta, bid, ask, urgent, 2 if urgent else 3)
