# Strategy: Works small "parent orders" like an agency desk, scheduling child slices evenly over 15-30 steps, starting and speeding up contrarian to signed trade flow (buy when sellers dominate, never chase buyers), mostly resting passively at the touch and crossing only small amounts to stay on schedule, then unwinding the same way.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.phase = "accum"
        self.side = 0
        self.size = 0
        self.length = 20.0
        self.clock = 0.0
        self.start_pos = 0
        self.last_pos = 0
        self.stale = 0
        self.flow_window = 20
        self.need_new = True

    # ---------- helpers ----------
    def _imbalance(self, vols):
        if not vols:
            return 0.0
        v = np.asarray(vols[-self.flow_window:], dtype=float)
        tot = float(np.sum(np.abs(v)))
        if tot <= 0:
            return 0.0
        # weight recent trades more
        w = np.linspace(0.5, 1.5, len(v))
        num = float(np.sum(w * v))
        den = float(np.sum(w * np.abs(v)))
        return num / den if den > 0 else 0.0

    def _rnd(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _start_accum(self, imb, pos):
        # Efficient markets: no view, just lean against transient flow (buy the dip).
        if imb < -0.1:
            s = 1
        elif imb > 0.1:
            s = -1
        else:
            s = 1 if np.random.rand() < 0.5 else -1
        self.side = s
        self.size = int(np.random.randint(35, 71))
        self.length = float(np.random.randint(15, 31))
        self.clock = 0.0
        self.start_pos = pos
        self.phase = "accum"
        self.need_new = False

    def _start_unwind(self, pos):
        self.phase = "unwind"
        self.length = float(np.random.randint(10, 26))
        self.clock = 0.0
        self.start_pos = pos

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        pos = int(obs.get("position", 0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not bb or bb <= 0:
            bb = mid - self.tick if mid > 0 else None
        if not ba or ba <= 0:
            ba = mid + self.tick if mid > 0 else None
        if bb is None or ba is None:
            return []
        bb = float(bb)
        ba = float(ba)
        spread = max(ba - bb, self.tick)

        if pos == self.last_pos:
            self.stale += 1
        else:
            self.stale = 0
        self.last_pos = pos

        imb = self._imbalance(obs.get("trade_volumes", []) or [])

        if self.need_new:
            self._start_accum(imb, pos)

        # ----- schedule target -----
        if self.phase == "accum":
            s = self.side
            # favourable = flow against our side (a dip when buying) -> go a bit faster
            favour = -s * imb
            if favour > 0.25:
                speed = 1.5
            elif favour < -0.35:
                speed = 0.5  # never chase
            else:
                speed = 1.0
            self.clock += speed
            frac = min(1.0, self.clock / self.length)
            target = self.start_pos + s * self.size * frac
            # buy a little more when price dips (sellers dominate)
            if favour > 0:
                target += s * self.size * 0.15 * favour
            target = int(round(target))
            if self.clock >= self.length:
                self._start_unwind(pos)
        else:
            # unwind toward flat, selling into buyers / buying into sellers
            s = -int(np.sign(self.start_pos)) if self.start_pos != 0 else 0
            favour = -s * imb if s != 0 else 0.0
            if favour > 0.25:
                speed = 1.5
            elif favour < -0.35:
                speed = 0.5
            else:
                speed = 1.0
            self.clock += speed
            frac = min(1.0, self.clock / self.length)
            target = int(round(self.start_pos * (1.0 - frac)))
            if self.clock >= self.length and abs(pos) <= 2:
                self.need_new = True
                self._start_accum(imb, pos)
                target = pos + self.side * max(1, int(round(self.size / self.length)))

        target = max(-self.max_pos, min(self.max_pos, target))
        d = target - pos

        # keep the desk moving: never sit idle
        if d == 0 and self.stale >= 1:
            dirn = self.side if self.phase == "accum" else (-int(np.sign(pos)) if pos != 0 else self.side)
            d = dirn if dirn != 0 else 1

        if d == 0:
            return []

        side = "buy" if d > 0 else "sell"
        sgn = 1 if d > 0 else -1
        need = min(abs(d), self.max_qty)

        not_chasing = (sgn > 0 and imb < 0.2) or (sgn < 0 and imb > -0.2)

        mkt = 0
        if abs(d) >= 6:
            mkt = min(abs(d) - 3, 5) if not_chasing else 2
        if self.stale >= 2:
            mkt = max(mkt, 2 if not_chasing else 1)
        elif self.stale >= 1 and mkt == 0:
            mkt = 1
        mkt = min(mkt, need)
        lim = need - mkt

        # respect position limit
        room = self.max_pos - pos if sgn > 0 else self.max_pos + pos
        if room <= 0:
            return []
        mkt = min(mkt, room)
        lim = min(lim, max(0, room - mkt))

        orders = []
        if mkt > 0:
            orders.append({"side": side, "type": "market", "qty": int(mkt)})
        if lim > 0:
            # rest passively at the touch; improve by a tick if the spread is wide
            if sgn > 0:
                px = bb + self.tick if spread >= 2.5 * self.tick else bb
                px = min(px, ba - self.tick)
            else:
                px = ba - self.tick if spread >= 2.5 * self.tick else ba
                px = max(px, bb + self.tick)
            orders.append({"side": side, "type": "limit", "price": self._rnd(px), "qty": int(lim)})

        return orders[: self.max_orders]
