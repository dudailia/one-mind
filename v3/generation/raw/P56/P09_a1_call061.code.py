import math
import numpy as np


class Strategy:
    """
    Co-located book-imbalance taker.
    Heavy bid, thin ask: lift the ask before it goes. Mirror for shorts.
    Out within a few ticks of the clock, always. If I'm holding it longer
    than a heartbeat, something went wrong.
    """

    MAX_HOLD = 5          # steps: hard time stop, cross the spread and leave
    SOFT_HOLD = 2         # steps: start working out passively after this
    BASE_THRESH = 0.45    # signal needed to fire
    HEAVY_RATIO = 2.5     # heavy side must be this many times the thin side

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = max(1, int(params.get("max_order_qty", 10)))
        self.max_orders = max(1, int(params.get("max_orders_per_tick", 10)))

        # moderate risk per shot, many shots
        self.pos_cap = max(1, min(self.max_pos, 4 * self.max_qty))
        self.clip = 2 * self.max_qty

        self.weights = [1.0, 0.6, 0.35, 0.2, 0.1]

        self.avg_spread = None
        self.avg_touch = None
        self.prev_signal = 0.0

        self.last_pos = 0
        self.entry_step = 0

        self.flat_cash = None
        self.bump = 0.0       # extra selectivity after losing round trips
        self.cooldown = 0

    # ---------- signal ----------

    def _flow(self, vols):
        recent = vols[-10:] if vols else []
        num = 0.0
        den = 0.0
        w = 1.0
        for v in reversed(recent):
            num += w * v
            den += w * abs(v)
            w *= 0.8
        return num / den if den > 0 else 0.0

    def _signal(self, bids, asks, vols):
        bq = float(bids[0][1])
        aq = float(asks[0][1])
        top = (bq - aq) / (bq + aq) if bq + aq > 0 else 0.0

        db = sum(w * float(l[1]) for w, l in zip(self.weights, bids))
        da = sum(w * float(l[1]) for w, l in zip(self.weights, asks))
        deep = (db - da) / (db + da) if db + da > 0 else 0.0

        return 0.55 * top + 0.30 * deep + 0.15 * self._flow(vols)

    # ---------- order helpers ----------

    def _slice(self, side, qty, price=None, room=None):
        room = self.max_orders if room is None else room
        out = []
        qty = int(qty)
        while qty > 0 and len(out) < room:
            q = min(qty, self.max_qty)
            if price is None:
                out.append({"side": side, "type": "market", "qty": q})
            else:
                out.append({"side": side, "type": "limit",
                            "price": round(price, 2), "qty": q})
            qty -= q
        return out

    def _dump(self, pos):
        return self._slice("sell" if pos > 0 else "buy", abs(pos))

    # ---------- bookkeeping ----------

    def _track(self, step, pos, cash):
        # The clock starts at first fill. Adding never resets it.
        if pos != 0 and (self.last_pos == 0 or pos * self.last_pos < 0):
            self.entry_step = step - 1

        if pos == 0:
            if self.flat_cash is not None and self.last_pos != 0:
                pnl = cash - self.flat_cash
                if pnl < 0:
                    self.bump = min(0.30, self.bump + 0.03)
                    self.cooldown = 1
                elif pnl > 0:
                    self.bump = max(0.0, self.bump - 0.04)
            self.flat_cash = cash

        self.last_pos = pos
        self.bump *= 0.997

    # ---------- main ----------

    def on_tick(self, obs: dict) -> list:
        step = int(obs["step"])
        pos = int(obs["position"])
        cash = float(obs["cash"])
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        self._track(step, pos, cash)

        # Half a book is no book. Get out if there is something to hit.
        if not bids or not asks:
            self.prev_signal = 0.0
            if (pos > 0 and bids) or (pos < 0 and asks):
                return self._dump(pos)
            return []

        bid, bid_q = float(bids[0][0]), float(bids[0][1])
        ask, ask_q = float(asks[0][0]), float(asks[0][1])
        spread = max(ask - bid, 0.0)
        touch = 0.5 * (bid_q + ask_q)

        if self.avg_spread is None:
            self.avg_spread = spread
            self.avg_touch = touch
        else:
            self.avg_spread += 0.03 * (spread - self.avg_spread)
            self.avg_touch += 0.03 * (touch - self.avg_touch)

        sig = self._signal(bids, asks, obs.get("trade_volumes") or [])
        building = sig - self.prev_signal
        self.prev_signal = sig

        orders = []

        # ----- manage what I hold -----
        if pos != 0:
            side = 1 if pos > 0 else -1
            age = step - self.entry_step
            edge = side * sig

            # Time stop, or the book turned on me: cross and leave.
            if age >= self.MAX_HOLD or edge < -0.20:
                return self._dump(pos)

            # Edge gone or getting old: work out at the touch.
            if edge < 0.20 or age >= self.SOFT_HOLD:
                improve = self.tick if spread > 2.5 * self.tick else 0.0
                if side > 0:
                    return self._slice("sell", pos, ask - improve)
                return self._slice("buy", -pos, bid + improve)

        # ----- look for a shot -----
        if self.cooldown > 0:
            self.cooldown -= 1
            return orders

        # Never pay up for an unusually wide market.
        if spread > max(2.0 * self.tick, 1.2 * self.avg_spread) + 1e-9:
            return orders

        # Wider spread means a bigger move is needed to pay for the cross.
        ticks_wide = spread / self.tick if self.tick > 0 else 1.0
        thresh = self.BASE_THRESH + self.bump
        thresh += 0.03 * min(max(ticks_wide - 1.0, 0.0), 5.0)
        thresh = min(thresh, 0.85)

        # A stale imbalance is already in the price.
        if abs(sig) < thresh or sig * building < -0.05:
            return orders

        direction = 1 if sig > 0 else -1
        heavy = bid_q if direction > 0 else ask_q
        thin = ask_q if direction > 0 else bid_q

        if heavy < self.HEAVY_RATIO * thin or thin > 1.1 * self.avg_touch:
            return orders

        size = self.clip if abs(sig) > thresh + 0.15 else self.max_qty
        size = min(size, int(math.ceil(thin)), self.pos_cap - direction * pos)
        if size <= 0:
            return orders

        # Marketable limit at the touch: take what is there, never chase.
        if direction > 0:
            orders += self._slice("buy", size, ask)
        else:
            orders += self._slice("sell", size, bid)

        return orders[:self.max_orders]
