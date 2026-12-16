import math
import numpy as np


class Strategy:
    """
    Stairs up, elevator down; I wait for the elevator.

    Mostly flat. Watches for a slow, calm grind higher (the bubble / the peg
    holding), then waits for the snap: a fast, outsized drop off the highs with
    sellers in control. When it comes, press the short hard and fast, add while
    it keeps falling, trail a stop off the lows, and get out when the panic is
    exhausted. Never long. Then sit back and wait for the next one.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.hist_cap = 400
        self.prev_mid = None
        self.var = None
        self.ema_fast = None
        self.ema_slow = None
        self.a_fast = 2.0 / (12 + 1)
        self.a_slow = 2.0 / (120 + 1)
        self.a_var = 0.03

        self.warmup = 60

        # trade state
        self.in_trade = False
        self.entry_price = 0.0
        self.entry_step = 0
        self.trough = 0.0
        self.stop_ref_peak = 0.0
        self.target = 0
        self.cooldown_until = 0

    # ---------------- helpers ----------------
    def _clean_mid(self, obs):
        mid = obs.get("mid", None)
        try:
            mid = float(mid)
        except Exception:
            mid = None
        if mid is None or not math.isfinite(mid) or mid <= 0:
            tp = obs.get("trade_prices") or []
            if tp:
                mid = float(tp[-1])
            elif self.prev_mid is not None:
                mid = self.prev_mid
            else:
                return None
        return mid

    def _sell_orders(self, qty, position, obs, aggressive=True):
        orders = []
        room = self.max_pos + position  # how much more we may sell
        qty = int(min(qty, room))
        if qty <= 0:
            return orders
        best_bid = obs.get("best_bid") or 0.0
        bids = obs.get("bids") or []
        depth = 0
        for lvl in bids[:3]:
            try:
                depth += int(lvl[1])
            except Exception:
                pass
        n = 0
        while qty > 0 and n < self.max_orders:
            q = min(self.max_qty, qty)
            if aggressive and (depth <= 0 or depth >= q):
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                depth -= q
            elif best_bid and best_bid > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(best_bid, 2), "qty": int(q)})
            else:
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
            qty -= q
            n += 1
        return orders

    def _buy_orders(self, qty, position, obs, aggressive=True):
        orders = []
        qty = int(min(qty, max(0, -position)))  # only cover, never go long
        if qty <= 0:
            return orders
        best_bid = obs.get("best_bid") or 0.0
        best_ask = obs.get("best_ask") or 0.0
        n = 0
        while qty > 0 and n < self.max_orders:
            q = min(self.max_qty, qty)
            if aggressive or not best_bid or best_bid <= 0:
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
            else:
                px = best_bid + self.tick
                if best_ask and best_ask > 0:
                    px = min(px, best_ask)
                orders.append({"side": "buy", "type": "limit",
                               "price": round(px, 2), "qty": int(q)})
            qty -= q
            n += 1
        return orders

    # ---------------- main ----------------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        step = int(obs.get("step", 0))
        position = int(obs.get("position", 0))
        mid = self._clean_mid(obs)
        if mid is None:
            return []

        # --- update state ---
        if self.prev_mid is not None and self.prev_mid > 0:
            r = math.log(mid / self.prev_mid)
            if self.var is None:
                self.var = r * r if r != 0 else 1e-8
            else:
                self.var = (1 - self.a_var) * self.var + self.a_var * r * r
        self.prev_mid = mid
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
        else:
            self.ema_fast += self.a_fast * (mid - self.ema_fast)
            self.ema_slow += self.a_slow * (mid - self.ema_slow)
        self.mids.append(mid)
        if len(self.mids) > self.hist_cap:
            del self.mids[: len(self.mids) - self.hist_cap]

        # never hold a long; flatten any stray long immediately
        if position > 0:
            orders = []
            q = position
            n = 0
            while q > 0 and n < self.max_orders:
                s = min(self.max_qty, q)
                orders.append({"side": "sell", "type": "market", "qty": int(s)})
                q -= s
                n += 1
            return orders

        if len(self.mids) < self.warmup or self.var is None:
            return []

        sigma = max(math.sqrt(self.var), 1e-5)
        m = self.mids
        L = len(m)

        # --- features ---
        w_short = 10
        past = m[-w_short - 1]
        z_drop = math.log(mid / past) / (sigma * math.sqrt(w_short))

        look_peak = min(80, L)
        recent_peak = max(m[-look_peak:])
        dd = math.log(mid / recent_peak)
        dd_z = dd / (sigma * math.sqrt(20))

        # "stairs up": was there a calm, persistent run-up before the drop?
        look_run = min(250, L)
        base = min(m[-look_run:-look_peak]) if look_run > look_peak + 5 else m[-look_run]
        runup = math.log(recent_peak / base) if base > 0 else 0.0
        runup_z = runup / (sigma * math.sqrt(look_run))
        stretch = math.log(recent_peak / self.ema_slow) / (sigma * math.sqrt(30))

        # break of recent support
        sup_win = m[-40:-w_short] if L > 45 else m[:-w_short]
        support = min(sup_win) if sup_win else mid
        broke_support = mid < support

        # order flow
        tv = obs.get("trade_volumes") or []
        tv = tv[-25:]
        tot = sum(abs(v) for v in tv)
        flow = (sum(tv) / tot) if tot > 0 else 0.0

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = sum(float(b[1]) for b in bids[:5]) if bids else 0.0
        aq = sum(float(a[1]) for a in asks[:5]) if asks else 0.0
        book_imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        trend_down = self.ema_fast < self.ema_slow

        orders = []

        # ================= FLAT: wait for the elevator =================
        if not self.in_trade:
            if position < 0:
                # leftover short from partial exits: cover patiently
                return self._buy_orders(-position, position, obs, aggressive=False)
            if step < self.cooldown_until:
                return []

            had_bubble = (runup_z > 1.0) or (stretch > 1.2)
            snap = (z_drop < -2.2) and (dd_z < -1.8)
            sellers = flow < -0.15
            confirm = sum([broke_support, trend_down or dd_z < -3.0,
                           sellers, book_imb < -0.1])

            if had_bubble and snap and confirm >= 2:
                conv = 0.5
                conv += 0.15 * min(2.0, max(0.0, -z_drop - 2.2))
                conv += 0.1 * min(2.0, max(0.0, runup_z - 1.0))
                conv += 0.1 if sellers else 0.0
                conv += 0.1 if broke_support else 0.0
                conv = min(1.0, conv)
                self.target = -int(round(self.max_pos * conv))
                self.in_trade = True
                self.entry_price = mid
                self.entry_step = step
                self.trough = mid
                self.stop_ref_peak = recent_peak
                # press hard: hit up to ~half the target immediately
                first = min(-self.target, max(self.max_qty * 5, -self.target // 2))
                return self._sell_orders(first, position, obs, aggressive=True)
            return []

        # ================= SHORT: ride the elevator =================
        self.trough = min(self.trough, mid)
        held = step - self.entry_step
        move_from_trough = math.log(mid / self.trough)
        gain = math.log(self.entry_price / mid)

        # trailing stop widens a bit as the move matures; tighter early on
        trail = sigma * math.sqrt(15) * (3.0 if gain > 0 else 3.5)
        hard_stop = mid >= self.stop_ref_peak or \
            math.log(mid / self.entry_price) > sigma * math.sqrt(30) * 3.0

        exhausted = (z_drop > 1.8 and flow > 0.3) or \
                    (held > 40 and gain > 0 and not trend_down and flow > 0.1)
        time_out = held > 400

        if hard_stop or move_from_trough > trail:
            # elevator stopped or reversed: get out now
            self.in_trade = False
            self.cooldown_until = step + 60
            return self._buy_orders(-position, position, obs, aggressive=True)

        if time_out or exhausted:
            # panic spent: take it off quickly but without paying up all at once
            if position >= 0:
                self.in_trade = False
                self.cooldown_until = step + 60
                return []
            if exhausted and z_drop > 2.5:
                self.in_trade = False
                self.cooldown_until = step + 60
                return self._buy_orders(-position, position, obs, aggressive=True)
            q = min(-position, self.max_qty * 3)
            orders = self._buy_orders(q, position, obs, aggressive=False)
            if -position - q <= 0:
                self.in_trade = False
                self.cooldown_until = step + 60
            return orders

        # keep pressing while it keeps falling
        if position > self.target:
            still_falling = (mid <= self.trough * (1 + sigma)) and (flow < 0.1)
            if still_falling or held < 3:
                need = position - self.target
                return self._sell_orders(min(need, self.max_qty * 3), position, obs,
                                         aggressive=True)

        # scale up conviction if the crash accelerates
        if z_drop < -3.0 and flow < -0.3 and self.target > -self.max_pos:
            self.target = -self.max_pos
            need = position - self.target
            if need > 0:
                return self._sell_orders(min(need, self.max_qty * 3), position, obs,
                                         aggressive=True)

        return []
