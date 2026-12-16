# Strategy: High-frequency residual-reversion trader that fades only the part of the very-fast (few-step) price displacement that is orthogonal to the slow EMA deviation, learned online by regression, so it trades short-lived overshoots independently of the slower trend/mean-reversion state, executing toward a rapidly decaying target with touch quotes and small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.a_fast = 0.35
        self.a_slow = 0.02
        self.ema_f = None
        self.ema_s = None

        self.cov_fs = 0.0
        self.var_s = 1.0
        self.var_e = 1.0

        self.n = 0
        self.tgt_s = 0.0
        self.last_pos = 0
        self.idle_steps = 0

    def _round_px(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)
        if not bids or not asks or mid <= 0 or best_bid <= 0 or best_ask <= 0:
            return []
        spread = best_ask - best_bid

        # work in ticks
        m = mid / self.tick
        if self.ema_f is None:
            self.ema_f = m
            self.ema_s = m
        self.ema_f += self.a_fast * (m - self.ema_f)
        self.ema_s += self.a_slow * (m - self.ema_s)
        self.n += 1

        df = m - self.ema_f   # fast displacement (few steps)
        ds = m - self.ema_s   # slow displacement (tens of steps)

        # online regression of fast displacement on slow displacement
        self.cov_fs = 0.99 * self.cov_fs + 0.01 * df * ds
        self.var_s = 0.99 * self.var_s + 0.01 * ds * ds
        beta = self.cov_fs / max(self.var_s, 1e-6)
        beta = max(-1.0, min(1.0, beta))

        # residual: the fast overshoot not explained by the slow state
        e = df - beta * ds
        self.var_e = 0.98 * self.var_e + 0.02 * e * e
        z = e / math.sqrt(max(self.var_e, 1e-6))
        z = max(-4.0, min(4.0, z))

        if self.n < 15:
            raw = 0.0
        else:
            raw = -math.tanh(0.9 * z)

        # fast decaying target (short holding period)
        target_now = raw * self.max_pos * 0.85
        self.tgt_s = 0.45 * self.tgt_s + 0.55 * target_now
        target = int(round(self.tgt_s))
        target = max(-self.max_pos, min(self.max_pos, target))

        if pos == self.last_pos:
            self.idle_steps += 1
        else:
            self.idle_steps = 0
        self.last_pos = pos

        orders = []
        gap = target - pos

        if spread > 2.5 * self.tick:
            bid_px = self._round_px(best_bid + self.tick)
            ask_px = self._round_px(best_ask - self.tick)
        else:
            bid_px = self._round_px(best_bid)
            ask_px = self._round_px(best_ask)
        if bid_px >= ask_px:
            bid_px = self._round_px(best_bid)
            ask_px = self._round_px(best_ask)

        wide = spread > 4.5 * self.tick
        mkt_thresh = 10 if wide else 6

        if abs(gap) >= mkt_thresh or (self.idle_steps >= 2 and abs(gap) >= 2):
            q = min(self.max_qty, abs(gap))
            side = "buy" if gap > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": int(q)})
            rem = abs(gap) - q
            if rem > 0:
                px = bid_px if side == "buy" else ask_px
                orders.append({"side": side, "type": "limit", "price": px,
                               "qty": int(min(self.max_qty, rem))})
        elif self.idle_steps >= 3:
            # forced activity: nudge toward target, else toward flat, else lean with signal
            if gap != 0:
                side = "buy" if gap > 0 else "sell"
            elif pos != 0:
                side = "sell" if pos > 0 else "buy"
            else:
                side = "buy" if raw >= 0 else "sell"
            if (side == "buy" and pos < self.max_pos) or (side == "sell" and pos > -self.max_pos):
                orders.append({"side": side, "type": "market", "qty": 1})
        else:
            buy_q = 1 + max(0, gap)
            sell_q = 1 + max(0, -gap)
            if pos + buy_q > self.max_pos:
                buy_q = max(0, self.max_pos - pos)
            if pos - sell_q < -self.max_pos:
                sell_q = max(0, pos + self.max_pos)
            if buy_q > 0:
                orders.append({"side": "buy", "type": "limit", "price": bid_px,
                               "qty": int(min(self.max_qty, buy_q))})
            if sell_q > 0:
                orders.append({"side": "sell", "type": "limit", "price": ask_px,
                               "qty": int(min(self.max_qty, sell_q))})

        return orders[: self.max_orders]
