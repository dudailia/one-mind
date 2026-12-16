import math
import numpy as np


class Strategy:
    """
    Lagos, 2007. The bank-stock boom.
    "In this market the patient buyer eats first."

    The book is thin, so whoever shows size moves the price. This desk never
    shows size on the way in. When the tape is red and the sellers are tired,
    it sits behind the bid in small lots, never larger than the crowd already
    standing there. Then it waits for others to push the price up. When the
    buyers turn greedy and start lifting offers, it hands them the stock:
    first by standing on the offer, and at the peak of the frenzy by hitting
    their bids outright. If the excitement turns while the desk still holds
    stock, it gets out before the margin calls come.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # slow memory = "where the stock belongs", fast = "where the crowd is now"
        self.a_slow = 2.0 / (160.0 + 1.0)
        self.a_fast = 2.0 / (25.0 + 1.0)
        self.a_var = 2.0 / (120.0 + 1.0)

        self.slow = None
        self.fast = None
        self.dev_var = None
        self.peak_z = 0.0

        self.last_pos = 0
        self.last_cash = None
        self.avg_cost = 0.0

        self.mode = "stalk"          # stalk -> ride -> distribute -> stalk
        self.cooldown = 0
        self.warmup = 40

    # ---------- helpers ----------
    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _update_cost(self, pos, cash):
        if self.last_cash is None:
            self.last_cash = cash
            self.last_pos = pos
            return
        dq = pos - self.last_pos
        dc = cash - self.last_cash
        if dq != 0:
            px = abs(dc / dq) if dq != 0 else 0.0
            if pos > 0 and dq > 0:
                old = max(self.last_pos, 0)
                self.avg_cost = (self.avg_cost * old + px * dq) / max(old + dq, 1)
            elif pos <= 0:
                self.avg_cost = 0.0 if pos == 0 else px
        self.last_pos = pos
        self.last_cash = cash

    def _flow(self, vols, n):
        if not vols:
            return 0.0
        v = np.asarray(vols[-n:], dtype=float)
        tot = np.sum(np.abs(v))
        if tot <= 0:
            return 0.0
        return float(np.sum(v) / tot)

    def _quiet_qty(self, level_qty, want):
        # never stand bigger than the crowd already at that price
        cap = max(1, int(0.6 * level_qty)) if level_qty > 0 else 2
        return int(max(0, min(self.max_qty, cap, want)))

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(obs.get("best_ask", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []
        vols = obs.get("trade_volumes", []) or []

        self._update_cost(pos, cash)

        if mid <= 0 or not math.isfinite(mid):
            return []
        if bb <= 0 or ba <= 0 or ba <= bb:
            bb = mid - self.tick
            ba = mid + self.tick

        # --- memory of the tape ---
        if self.slow is None:
            self.slow = mid
            self.fast = mid
            self.dev_var = (0.002 * mid) ** 2
        self.slow += self.a_slow * (mid - self.slow)
        self.fast += self.a_fast * (mid - self.fast)
        dev = mid - self.slow
        self.dev_var += self.a_var * (dev * dev - self.dev_var)
        sig = max(math.sqrt(max(self.dev_var, 0.0)), 2 * self.tick, 1e-4 * mid)
        z = dev / sig

        if obs.get("step", 0) < self.warmup:
            return []

        flow_short = self._flow(vols, 12)
        flow_long = self._flow(vols, 40)
        bid_q = float(bids[0][1]) if bids else 0.0
        ask_q = float(asks[0][1]) if asks else 0.0
        bid_q2 = float(bids[1][1]) if len(bids) > 1 else bid_q
        ask_q2 = float(asks[1][1]) if len(asks) > 1 else ask_q

        orders = []

        # never sit short: this desk rides the boom, it does not fight it
        if pos < 0:
            q = min(self.max_qty, -pos)
            orders.append({"side": "buy", "type": "market", "qty": int(q)})
            return orders

        if self.cooldown > 0:
            self.cooldown -= 1

        # --- the margin call: a loaded book that keeps sinking gets cut ---
        if pos > 0 and self.avg_cost > 0:
            stop_line = self.avg_cost - 4.5 * sig
            if mid < stop_line and flow_long < -0.2:
                q = min(self.max_qty, max(1, pos // 2))
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                self.mode = "stalk"
                self.cooldown = 60
                self.peak_z = 0.0
                return orders

        # --- state transitions ---
        excitement = (z > 1.3 and flow_long > 0.15) or \
                     (pos > 0 and self.avg_cost > 0 and mid > self.avg_cost + 2.5 * sig and flow_short > 0.25)
        if pos > 0 and excitement:
            self.mode = "distribute"
        elif pos > 0 and self.mode == "stalk" and z > -0.3:
            self.mode = "ride"
        elif pos == 0 and self.mode != "stalk":
            self.mode = "stalk"
            self.peak_z = 0.0

        # ================= STALK: buy quietly into weakness =================
        weak = z < -0.8 and flow_long < 0.1
        if self.cooldown == 0 and weak and self.mode in ("stalk", "ride"):
            depth = min(1.0, max(0.0, (-z - 0.8) / 1.8))
            target = int(self.max_pos * (0.35 + 0.65 * depth))
            need = target - pos
            # sellers exhausting (short flow less negative than long) = better fill odds
            exhausting = flow_short > flow_long
            if need > 0:
                q1 = self._quiet_qty(bid_q, min(need, 4 if not exhausting else 6))
                if q1 > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._rt(bb), "qty": q1})
                    need -= q1
                if need > 0:
                    q2 = self._quiet_qty(bid_q2, min(need, 5))
                    if q2 > 0:
                        orders.append({"side": "buy", "type": "limit",
                                       "price": self._rt(bb - self.tick), "qty": q2})
                        need -= q2
                if need > 0 and z < -2.0:
                    q3 = min(self.max_qty, need, 6)
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._rt(bb - 2 * self.tick), "qty": int(q3)})
            if pos > 0 and self.mode == "stalk":
                self.mode = "ride"
            return orders[: self.max_orders]

        # ================= RIDE: let others push it up =================
        if self.mode == "ride":
            # a patient bid stays under the market only if still cheap vs. home
            if self.cooldown == 0 and pos < self.max_pos and z < -0.3 and flow_short < 0:
                q = self._quiet_qty(bid_q2, min(3, self.max_pos - pos))
                if q > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._rt(bb - self.tick), "qty": q})
            # small standing offer far above: catch a sudden lift
            if pos > 0 and self.avg_cost > 0:
                far = max(ba + 3 * self.tick, self.avg_cost + 3.0 * sig)
                orders.append({"side": "sell", "type": "limit",
                               "price": self._rt(far), "qty": int(min(3, pos))})
            return orders[: self.max_orders]

        # ================= DISTRIBUTE: sell into the excitement =================
        if self.mode == "distribute" and pos > 0:
            self.peak_z = max(self.peak_z, z)
            heat = min(1.0, max(0.0, (z - 1.0) / 2.5))
            keep = int(self.max_pos * (1.0 - heat) * 0.6)
            to_sell = max(0, pos - keep)

            fading = self.peak_z > 1.5 and (z < self.peak_z - 1.0 or flow_short < -0.2)
            frenzy = z > 2.8 and flow_short > 0.45

            if fading:
                # the crowd has turned; leave before the door narrows
                q = min(self.max_qty, pos, max(4, pos // 3))
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                rest = pos - q
                if rest > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._rt(ba), "qty": int(min(self.max_qty, rest))})
                if z < 0.3:
                    self.mode = "ride" if pos - q > 0 else "stalk"
                    self.peak_z = 0.0
                return orders[: self.max_orders]

            if frenzy and to_sell > 0:
                # buyers are lifting everything: feed them, and hit the bid too
                qm = min(self.max_qty, to_sell, max(2, int(bid_q * 0.7)))
                orders.append({"side": "sell", "type": "market", "qty": int(qm)})
                to_sell -= qm

            if to_sell > 0:
                # stand on the offer, let the eager buyer lift us
                q1 = min(self.max_qty, to_sell, max(2, int(0.8 * max(ask_q, 3))))
                orders.append({"side": "sell", "type": "limit",
                               "price": self._rt(ba), "qty": int(q1)})
                to_sell -= q1
            if to_sell > 0:
                q2 = min(self.max_qty, to_sell)
                orders.append({"side": "sell", "type": "limit",
                               "price": self._rt(ba + self.tick), "qty": int(q2)})
                to_sell -= q2
            if to_sell > 0 and flow_short > 0.3:
                q3 = min(self.max_qty, to_sell)
                orders.append({"side": "sell", "type": "limit",
                               "price": self._rt(ba + 2 * self.tick), "qty": int(q3)})

            if z < 0.5 and not excitement:
                self.mode = "ride"
                self.peak_z = 0.0
            return orders[: self.max_orders]

        return orders[: self.max_orders]
