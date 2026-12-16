# Strategy: Trend-following position manager that enters in the direction of a blended momentum/order-flow signal, scales in with marketable limit orders, holds each position for a planned 12-40 steps (exiting early only on a strong reversal after 10 steps or on a stop), makes small same-direction adjustments to stay active, and unwinds in chunks based on its own position and holding time.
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

        self.prev_pos = 0
        self.hold = 0
        self.idle = 0
        self.flat_steps = 0
        self.direction = 0
        self.planned_hold = 30
        self.entry_price = None
        self.exiting = False
        self.nudge_flip = False

    # ---------- helpers ----------
    def _valid(self, x):
        try:
            return x is not None and math.isfinite(float(x)) and float(x) > 0
        except Exception:
            return False

    def _signal(self, obs, mid):
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
            self.vol = max(mid * 1e-4, self.tick)
            self.last_mid = mid
        dm = mid - self.last_mid
        self.last_mid = mid
        self.ema_f += 0.25 * (mid - self.ema_f)
        self.ema_s += 0.05 * (mid - self.ema_s)
        self.vol += 0.05 * (abs(dm) - self.vol)
        v = max(self.vol, self.tick * 0.25)

        z_mom = (self.ema_f - self.ema_s) / (v * 3.0)
        mom = math.tanh(z_mom / 2.0)

        flow = 0.0
        tv = obs.get("trade_volumes") or []
        if len(tv) > 0:
            arr = np.asarray(tv[-20:], dtype=float)
            denom = float(np.sum(np.abs(arr)))
            if denom > 0:
                flow = float(np.sum(arr)) / denom

        book = 0.0
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = sum(float(q) for _, q in bids[:3]) if bids else 0.0
        aq = sum(float(q) for _, q in asks[:3]) if asks else 0.0
        if bq + aq > 0:
            book = (bq - aq) / (bq + aq)

        return 0.55 * mom + 0.30 * flow + 0.15 * book

    def _order(self, side, qty, obs):
        qty = int(min(qty, self.max_qty))
        if qty <= 0:
            return None
        if side == "buy":
            levels = obs.get("asks") or []
        else:
            levels = obs.get("bids") or []
        if not levels:
            return {"side": side, "type": "market", "qty": qty}
        cum = 0.0
        price = float(levels[0][0])
        for p, q in levels:
            price = float(p)
            cum += float(q)
            if cum >= qty:
                break
        price = round(round(price / self.tick) * self.tick, 2)
        return {"side": side, "type": "limit", "price": price, "qty": qty}

    def _start_position(self, d, mid):
        self.direction = d
        self.planned_hold = int(np.random.randint(12, 41))
        self.entry_price = mid
        self.exiting = False

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = obs.get("mid")
        if not self._valid(mid):
            bb, ba = obs.get("best_bid"), obs.get("best_ask")
            if self._valid(bb) and self._valid(ba):
                mid = 0.5 * (float(bb) + float(ba))
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        mid = float(mid)
        sig = self._signal(obs, mid)
        pos = int(obs.get("position", 0))

        # --- bookkeeping on own position / holding time ---
        if pos != self.prev_pos:
            self.idle = 0
        else:
            self.idle += 1

        if pos == 0:
            self.hold = 0
            self.flat_steps += 1
            if not self.exiting:
                pass
            self.exiting = False if self.direction == 0 else self.exiting
        else:
            self.flat_steps = 0
            d_now = 1 if pos > 0 else -1
            if self.prev_pos == 0 or (self.prev_pos > 0) != (pos > 0):
                self.hold = 0
                if self.direction != d_now:
                    self._start_position(d_now, mid)
            else:
                self.hold += 1
        self.prev_pos = pos

        strength = min(1.0, abs(sig))
        size = int(round(self.max_pos * (0.4 + 0.6 * strength)))
        size = max(10, min(self.max_pos, size))

        target = pos

        if pos == 0:
            self.exiting = False
            d = 1 if sig > 0 else (-1 if sig < 0 else 0)
            if d == 0:
                tv = obs.get("trade_volumes") or []
                d = 1 if (tv and tv[-1] > 0) else -1
            if abs(sig) > 0.15 or self.flat_steps >= 2:
                self._start_position(d, mid)
                target = d * size
            else:
                self.direction = 0
        else:
            d = 1 if pos > 0 else -1
            self.direction = d
            if self.entry_price is None:
                self.entry_price = mid
            adverse = -d * (mid - self.entry_price)
            stop_dist = max(0.006 * self.entry_price, 8.0 * max(self.vol, self.tick))
            reversal = (d * sig < -0.35)

            if (not self.exiting) and (
                self.hold >= self.planned_hold
                or (self.hold >= 10 and reversal)
                or adverse > stop_dist
            ):
                self.exiting = True

            if self.exiting:
                target = 0
            else:
                if d * sig >= 0:
                    want = d * size
                    # only build or trim gently while holding in the same direction
                    if abs(want) > abs(pos):
                        target = want
                    elif abs(pos) - abs(want) > 30:
                        target = pos - d * 5
                    else:
                        target = pos
                else:
                    target = pos  # signal against but within min hold: keep

                # keep active: small same-direction adjustment if idle
                if target == pos and self.idle >= 2:
                    if abs(pos) >= self.max_pos - 2 or self.nudge_flip:
                        target = pos - d * 2
                    else:
                        target = pos + d * 2
                    self.nudge_flip = not self.nudge_flip
                    if target != 0 and (target > 0) != (d > 0):
                        target = pos

        target = max(-self.max_pos, min(self.max_pos, int(target)))
        diff = target - pos
        orders = []
        if diff != 0:
            side = "buy" if diff > 0 else "sell"
            o = self._order(side, abs(diff), obs)
            if o is not None:
                orders.append(o)
        return orders[: self.max_orders]
