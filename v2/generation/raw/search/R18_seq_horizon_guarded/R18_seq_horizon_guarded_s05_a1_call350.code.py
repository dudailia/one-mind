# Strategy: Short-horizon exhaustion fade that bets against sharp mid-price displacements from a fast trade-VWAP/EMA anchor, sized up when an aggressive-flow burst caused the move and a deep-book (levels 2-5) wall stands against it, then exits on reversion, a volatility stop, or after at most 10 steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_mid = None
        self.ema_fast = None
        self.vol = None
        self.hold = 0
        self.last_sign = 0
        self.avg_entry = None
        self.prev_pos = 0
        self.cooldown = 0
        self.blocked_sign = 0

    # ------------------------------------------------------------------ helpers
    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _deep_wall(self, bids, asks):
        b = sum(q for _, q in bids[1:5]) if len(bids) > 1 else 0.0
        a = sum(q for _, q in asks[1:5]) if len(asks) > 1 else 0.0
        tot = a + b
        if tot <= 0:
            return 0.0
        return (a - b) / tot  # >0: heavier supply overhead

    def _orders_for(self, diff, urgent, best_bid, best_ask, spread):
        orders = []
        side = "buy" if diff > 0 else "sell"
        remaining = abs(int(diff))
        if remaining == 0:
            return orders
        if urgent:
            mkt_qty = remaining
            lim_qty = 0
        else:
            mkt_qty = remaining // 2
            lim_qty = remaining - mkt_qty
        # limit price: improve by one tick when spread allows, else join
        if side == "buy":
            lp = best_bid + self.tick if spread > 1.5 * self.tick else best_bid
            lp = min(lp, best_ask - self.tick) if spread > 1.5 * self.tick else lp
        else:
            lp = best_ask - self.tick if spread > 1.5 * self.tick else best_ask
            lp = max(lp, best_bid + self.tick) if spread > 1.5 * self.tick else lp
        lp = self._round(lp)
        while mkt_qty > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, mkt_qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            mkt_qty -= q
        while lim_qty > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, lim_qty)
            orders.append({"side": side, "type": "limit", "price": lp, "qty": int(q)})
            lim_qty -= q
        return orders

    # ------------------------------------------------------------------ main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = float(obs.get("mid", 0.0))
        best_bid = float(obs.get("best_bid", mid))
        best_ask = float(obs.get("best_ask", mid))
        spread = float(obs.get("spread", best_ask - best_bid))
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []
        tp = obs.get("trade_prices", []) or []
        tv = obs.get("trade_volumes", []) or []
        pos = int(obs.get("position", 0))

        if mid <= 0 or best_bid <= 0 or best_ask <= 0:
            return []

        # --- volatility and fast anchor
        if self.prev_mid is None:
            self.prev_mid = mid
            self.ema_fast = mid
            self.vol = 2 * self.tick
        dm = abs(mid - self.prev_mid)
        self.vol = 0.9 * self.vol + 0.1 * max(dm, 0.5 * self.tick)
        self.prev_mid = mid
        self.ema_fast = 0.78 * self.ema_fast + 0.22 * mid  # ~8-step EMA
        vol = max(self.vol, self.tick)

        # --- trade VWAP anchor and flow burst
        n = min(len(tp), len(tv))
        vwap = self.ema_fast
        burst = 1.0
        flow_frac = 0.0
        if n >= 5:
            p = np.asarray(tp[-n:], dtype=float)
            v = np.asarray(tv[-n:], dtype=float)
            av = np.abs(v)
            if av.sum() > 0:
                vwap = float((p * av).sum() / av.sum())
            k = min(5, n)
            recent_abs = float(av[-k:].sum())
            base = float(av.mean()) * k
            if base > 0:
                burst = recent_abs / base
            if recent_abs > 0:
                flow_frac = float(v[-k:].sum()) / recent_abs

        anchor = 0.5 * vwap + 0.5 * self.ema_fast
        z = (mid - anchor) / (vol * 2.0)
        z = max(-4.0, min(4.0, z))

        # --- conditioning: fade harder when aggressive flow drove the move
        zs = 1.0 if z > 0 else -1.0
        if flow_frac * zs > 0.3:
            mult = 1.0 + 0.4 * min(max(burst - 1.0, 0.0), 2.5)
        elif flow_frac * zs < -0.3:
            mult = 0.5  # price moved against flow: less of an overreaction
        else:
            mult = 0.8
        wall = self._deep_wall(bids, asks)
        mult *= max(0.5, min(1.5, 1.0 + 0.6 * wall * zs))
        score = -z * mult  # contrarian

        # --- position bookkeeping
        sign = (pos > 0) - (pos < 0)
        if sign != 0 and sign == self.last_sign:
            self.hold += 1
        else:
            self.hold = 0 if sign == 0 else 1
        if sign == 0:
            self.avg_entry = None
        elif self.avg_entry is None or sign != self.last_sign:
            self.avg_entry = mid
        elif abs(pos) > abs(self.prev_pos):
            added = abs(pos) - abs(self.prev_pos)
            self.avg_entry = (self.avg_entry * abs(self.prev_pos) + mid * added) / abs(pos)
        self.last_sign = sign
        self.prev_pos = pos
        if self.cooldown > 0:
            self.cooldown -= 1
            if self.cooldown == 0:
                self.blocked_sign = 0

        def size_for(s):
            frac = min(1.0, abs(s) / 3.0)
            return int(max(10, round(frac * self.max_pos)))

        enter_th, keep_th = 1.1, 0.35
        urgent = False
        target = pos

        # --- risk exits
        stop_hit = False
        if sign != 0 and self.avg_entry is not None:
            pnl_ps = (mid - self.avg_entry) * sign
            if pnl_ps < -max(3.5 * vol, 3 * self.tick):
                stop_hit = True
        if sign != 0 and (self.hold >= 10 or stop_hit):
            target = 0
            urgent = True
            self.cooldown = 3
            self.blocked_sign = sign
        elif sign == 0:
            ssign = 1 if score > 0 else -1
            if abs(score) > enter_th and ssign != self.blocked_sign:
                target = ssign * size_for(score)
                urgent = abs(score) > 2.2
            else:
                target = 0
        else:
            if score * sign > keep_th:
                target = sign * size_for(score)
            elif score * sign < -enter_th and -sign != self.blocked_sign:
                target = -sign * size_for(score)
                urgent = True
            else:
                target = 0  # displacement has reverted: take profit
                urgent = True

        target = max(-self.max_pos, min(self.max_pos, int(target)))
        diff = target - pos
        # avoid tiny rebalances unless flattening
        if target != 0 and abs(diff) < 4:
            return []
        diff = max(-2 * self.max_qty, min(2 * self.max_qty, diff)) if not urgent else \
            max(-3 * self.max_qty, min(3 * self.max_qty, diff))
        return self._orders_for(diff, urgent, best_bid, best_ask, spread)
