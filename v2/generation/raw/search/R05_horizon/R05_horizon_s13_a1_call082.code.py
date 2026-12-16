# Strategy: Medium-horizon trend follower that builds a position from an EMA-crossover, order-flow and book-imbalance score, holds each directional view for roughly 10-50 steps (minimum hold, time stop, volatility stop), and keeps trading through small passive and active inventory adjustments around the target.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.ema_f = None
        self.ema_s = None
        self.vol = None
        self.last_mid = None

        self.a_f = 2.0 / (12 + 1)
        self.a_s = 2.0 / (48 + 1)
        self.a_v = 0.05

        self.cur_dir = 0
        self.entry_step = 0
        self.entry_price = 0.0
        self.flat_since = 0

        self.prev_pos = 0
        self.idle = 0
        self.jitter = 1
        self.n = 0

    # ---------- helpers ----------
    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _clip_buy(self, qty, pos):
        room = self.max_pos - pos
        return int(max(0, min(qty, room, self.max_qty)))

    def _clip_sell(self, qty, pos):
        room = self.max_pos + pos
        return int(max(0, min(qty, room, self.max_qty)))

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        self.n += 1
        step = int(obs.get("step", self.n))
        pos = int(obs.get("position", 0))

        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if mid is None or not math.isfinite(mid) or mid <= 0:
            if bb and ba and math.isfinite(bb) and math.isfinite(ba):
                mid = 0.5 * (bb + ba)
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        have_bid = bb is not None and math.isfinite(bb) and bb > 0
        have_ask = ba is not None and math.isfinite(ba) and ba > 0

        # activity tracking
        if pos != self.prev_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.prev_pos = pos

        # ---- indicators ----
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
            self.vol = max(self.tick, mid * 1e-4)
            self.last_mid = mid
        d = mid - self.last_mid
        self.last_mid = mid
        self.ema_f += self.a_f * (mid - self.ema_f)
        self.ema_s += self.a_s * (mid - self.ema_s)
        self.vol += self.a_v * (abs(d) - self.vol)
        vol = max(self.vol, self.tick * 0.5)

        trend = (self.ema_f - self.ema_s) / (vol * 3.0 + self.tick)

        tv = obs.get("trade_volumes") or []
        if len(tv) > 0:
            arr = np.asarray(tv[-25:], dtype=float)
            denom = float(np.sum(np.abs(arr))) + 1.0
            flow = float(np.sum(arr)) / denom
        else:
            flow = 0.0

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = sum(float(q) for _, q in bids[:3]) if bids else 0.0
        aq = sum(float(q) for _, q in asks[:3]) if asks else 0.0
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        score = 0.8 * math.tanh(trend) + 0.35 * flow + 0.15 * imb
        warm = self.n > 40

        # ---- directional state machine (10-50 step holds) ----
        enter_th = 0.45
        if not warm:
            self.cur_dir = 0
        elif self.cur_dir == 0:
            if step - self.flat_since >= 3:
                if score > enter_th:
                    self._enter(1, step, mid)
                elif score < -enter_th:
                    self._enter(-1, step, mid)
        else:
            held = step - self.entry_step
            adverse = (self.entry_price - mid) * self.cur_dir
            stop = adverse > 6.0 * vol * math.sqrt(max(1, held)) ** 0.5 + 4 * self.tick
            s_dir = score * self.cur_dir
            if stop and held >= 3:
                self.cur_dir = 0
                self.flat_since = step
            elif held >= 10 and s_dir < -0.15:
                if abs(score) > enter_th:
                    self._enter(-self.cur_dir, step, mid)
                else:
                    self.cur_dir = 0
                    self.flat_since = step
            elif held >= 50 and s_dir < 0.6:
                self.cur_dir = 0
                self.flat_since = step
            elif held >= 80:
                self.cur_dir = 0
                self.flat_since = step

        # ---- target position ----
        if self.cur_dir == 0:
            target = 0
        else:
            strength = min(1.0, max(0.0, (abs(score) - 0.2) / 0.8))
            mag = 40 + 60 * strength
            mag = int(round(mag / 10.0) * 10)
            target = self.cur_dir * min(self.max_pos, mag)

        orders = []
        delta = target - pos

        def add(side, typ, qty, price=None):
            if len(orders) >= self.max_orders or qty <= 0:
                return
            o = {"side": side, "type": typ, "qty": int(qty)}
            if typ == "limit":
                o["price"] = self._rp(price)
            orders.append(o)

        spread = (ba - bb) if (have_bid and have_ask) else None

        if abs(delta) >= 10:
            # aggressive build/unwind toward target
            if delta > 0:
                add("buy", "market", self._clip_buy(min(delta, self.max_qty), pos))
            else:
                add("sell", "market", self._clip_sell(min(-delta, self.max_qty), pos))
        elif abs(delta) >= 3:
            # finish the move passively, improve if spread allows
            q = abs(delta)
            if delta > 0 and have_bid:
                px = bb + self.tick if (spread is not None and spread > 1.5 * self.tick) else bb
                add("buy", "limit", self._clip_buy(q, pos), px)
            elif delta < 0 and have_ask:
                px = ba - self.tick if (spread is not None and spread > 1.5 * self.tick) else ba
                add("sell", "limit", self._clip_sell(q, pos), px)
            if self.idle >= 2:
                if delta > 0:
                    add("buy", "market", self._clip_buy(2, pos))
                else:
                    add("sell", "market", self._clip_sell(2, pos))
        else:
            # near target: quote both sides with skew to keep inventory turning
            skew = target - pos  # in [-2, 2]
            bq_ = 2 + max(0, skew)
            aq_ = 2 + max(0, -skew)
            if have_bid:
                add("buy", "limit", self._clip_buy(bq_, pos), bb)
            if have_ask:
                add("sell", "limit", self._clip_sell(aq_, pos), ba)
            if self.idle >= 2:
                if delta > 0:
                    side = "buy"
                elif delta < 0:
                    side = "sell"
                else:
                    side = "buy" if self.jitter > 0 else "sell"
                    self.jitter = -self.jitter
                if side == "buy":
                    add("buy", "market", self._clip_buy(2, pos))
                else:
                    add("sell", "market", self._clip_sell(2, pos))

        return orders

    def _enter(self, direction, step, mid):
        self.cur_dir = direction
        self.entry_step = step
        self.entry_price = mid
