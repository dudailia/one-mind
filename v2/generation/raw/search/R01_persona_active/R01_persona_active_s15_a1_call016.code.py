# Strategy: Insider-chaser that jumps on sharp price moves backed by aggressive order flow with full-size market orders, grabs quick profits, dumps losers, and probes with small flow-following trades when the tape goes quiet.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.last_pos = 0
        self.last_cash = None
        self.entry = None
        self.hold_steps = 0
        self.idle = 0
        self.cooldown = 0

    def _orders(self, side, qty, limit_n=None):
        out = []
        n_max = self.max_orders if limit_n is None else min(limit_n, self.max_orders)
        while qty > 0 and len(out) < n_max:
            q = min(qty, self.max_qty)
            out.append({"side": side, "type": "market", "qty": int(q)})
            qty -= q
        return out

    def _update_entry(self, pos, cash):
        if self.last_cash is None:
            self.last_cash = cash
            self.last_pos = pos
            return
        d = pos - self.last_pos
        if d != 0:
            px = -(cash - self.last_cash) / d
            if px <= 0 or not math.isfinite(px):
                px = self.mids[-1] if self.mids else None
            lp = self.last_pos
            if pos == 0:
                self.entry = None
            elif lp == 0 or (lp > 0) != (pos > 0):
                self.entry = px
                self.hold_steps = 0
            elif abs(pos) > abs(lp):
                if self.entry is None:
                    self.entry = px
                else:
                    self.entry = (self.entry * abs(lp) + px * abs(d)) / abs(pos)
        self.last_pos = pos
        self.last_cash = cash

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if (not mid or mid <= 0) and bb and ba:
            mid = 0.5 * (bb + ba)
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        if mid <= 0:
            return []
        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-200:]
        self._update_entry(pos, cash)
        if pos != 0:
            self.hold_steps += 1
        else:
            self.hold_steps = 0
        if self.cooldown > 0:
            self.cooldown -= 1

        tv = obs.get("trade_volumes", []) or []
        recent_flow = float(sum(tv[-10:])) if tv else 0.0
        tot_flow = float(sum(abs(v) for v in tv[-10:])) if tv else 0.0
        flow_imb = recent_flow / tot_flow if tot_flow > 0 else 0.0

        if len(self.mids) < 8:
            # Even early on, somebody knows: follow the tape lightly.
            if abs(flow_imb) > 0.3 and abs(pos) < 20:
                return self._orders("buy" if flow_imb > 0 else "sell", 2, 1)
            return []

        arr = np.asarray(self.mids[-60:], dtype=float)
        diffs = np.diff(arr)
        vol = float(np.std(diffs)) if diffs.size > 2 else 0.0
        vol = max(vol, self.tick * 0.5, mid * 1e-4)
        k = 5
        move = arr[-1] - arr[-1 - k]
        z = move / (vol * math.sqrt(k))
        jolt = (arr[-1] - arr[-2]) / vol

        orders = []

        # --- Manage existing position: grab profits fast, dump losers ---
        if pos != 0 and self.entry is not None:
            sgn = 1 if pos > 0 else -1
            pnl_ps = (mid - self.entry) * sgn
            take = max(2.5 * vol, 3 * self.tick, mid * 0.002)
            stop = max(6.0 * vol, 8 * self.tick, mid * 0.006)
            close_side = "sell" if pos > 0 else "buy"
            against = (z * sgn < -1.5) or (jolt * sgn < -2.5)
            if pnl_ps >= take:
                # Grab it. Take most off the table now.
                q = max(self.max_qty, int(abs(pos) * 0.7))
                orders = self._orders(close_side, min(q, abs(pos)))
                self.idle = 0
                return orders
            if pnl_ps <= -stop or against:
                orders = self._orders(close_side, abs(pos))
                self.cooldown = 2
                self.idle = 0
                return orders
            if self.hold_steps > 25:
                # The insiders went home; nobody is moving it. Bleed out.
                orders = self._orders(close_side, min(abs(pos), self.max_qty), 1)
                self.idle = 0
                return orders

        # --- Sharp move: somebody knows. Join immediately. ---
        strong = abs(z) > 2.0 or abs(jolt) > 3.0
        if strong and self.cooldown == 0:
            d = 1 if (z if abs(z) > 2.0 else jolt) > 0 else -1
            # Flow confirmation makes it bigger; contrary flow makes it smaller.
            conf = flow_imb * d
            size = 30 if conf > 0.2 else (20 if conf > -0.2 else 10)
            if abs(z) > 3.5:
                size += 20
            target = max(-self.max_pos, min(self.max_pos, pos + d * size))
            dq = target - pos
            if dq != 0:
                orders = self._orders("buy" if dq > 0 else "sell", abs(dq))
                self.idle = 0
                return orders

        # --- Medium move with flow behind it: smaller chase ---
        if abs(z) > 1.2 and abs(flow_imb) > 0.3 and (z > 0) == (flow_imb > 0):
            d = 1 if z > 0 else -1
            if pos * d < 40:
                orders = self._orders("buy" if d > 0 else "sell", 10, 1)
                self.idle = 0
                return orders

        # --- Quiet tape: don't sit idle, probe where the flow points ---
        self.idle += 1
        if self.idle >= 2:
            self.idle = 0
            if pos != 0 and abs(pos) > 30:
                side = "sell" if pos > 0 else "buy"
                return self._orders(side, min(abs(pos), 5), 1)
            if abs(flow_imb) > 0.1:
                d = 1 if flow_imb > 0 else -1
            else:
                d = 1 if z >= 0 else -1
            if abs(pos + 3 * d) <= self.max_pos:
                return self._orders("buy" if d > 0 else "sell", 3, 1)
            side = "sell" if pos > 0 else "buy"
            return self._orders(side, 3, 1)

        return orders
