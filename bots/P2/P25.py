import math
import numpy as np


class Strategy:
    """
    Cash melts in my hand, so I hold shares.

    A retail investor fleeing a collapsing currency. Being in cash is the
    real risk. The plan is to get long early, stay close to fully invested,
    and treat every dip as a gift for buying more. Shares are sold only when
    forced, which here means a margin-call-like drawdown that makes the
    broker's app start demanding money.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.start_equity = None
        self.peak_equity = None
        self.mids = []
        self.forced_cooldown = 0

        # Fraction of equity loss from peak that counts as "being forced" out.
        self.forced_dd = 0.45
        # Rough cost basis, used only for "averaging down" feelings.
        self.avg_cost = None

    def _rnd(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _update_cost(self, prev_pos, pos, mid):
        # Approximate average cost from position changes at the current mid.
        if pos > prev_pos and pos > 0:
            added = pos - max(prev_pos, 0)
            if self.avg_cost is None or prev_pos <= 0:
                self.avg_cost = mid
            else:
                self.avg_cost = (self.avg_cost * prev_pos + mid * added) / pos
        elif pos <= 0:
            self.avg_cost = None

    def on_tick(self, obs: dict) -> list:
        orders = []
        mid = float(obs.get("mid", 0.0) or 0.0)
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))

        if mid <= 0 or not math.isfinite(mid):
            return orders
        if best_ask <= 0 or not math.isfinite(best_ask):
            best_ask = mid + self.tick
        if best_bid <= 0 or not math.isfinite(best_bid):
            best_bid = max(mid - self.tick, self.tick)

        # Track equity and cost basis.
        equity = cash + pos * mid
        if self.start_equity is None:
            self.start_equity = equity
            self.peak_equity = equity
            self.last_pos = pos
        self.peak_equity = max(self.peak_equity, equity)
        self._update_cost(self.last_pos, pos, mid)
        self.last_pos = pos

        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-200:]

        # Forced selling: only under a deep drawdown, and only a slice at a time.
        if self.forced_cooldown > 0:
            self.forced_cooldown -= 1
        base = max(abs(self.peak_equity), 1e-9)
        drawdown = (self.peak_equity - equity) / base
        if pos > 0 and drawdown > self.forced_dd and self.forced_cooldown == 0:
            q = min(self.max_qty, pos, max(1, pos // 4))
            orders.append({"side": "sell", "type": "market", "qty": int(q)})
            self.forced_cooldown = 20
            # Reset reference so we don't keep dumping; the pain resets too.
            self.peak_equity = equity
            return orders

        # Short positions are never wanted. If one exists, cover it right away.
        if pos < 0:
            q = min(self.max_qty, -pos)
            orders.append({"side": "buy", "type": "market", "qty": int(q)})
            return orders

        room = self.max_pos - pos
        if room <= 0:
            return orders

        # Dip detection.
        prices = obs.get("trade_prices") or []
        vols = obs.get("trade_volumes") or []
        dip = False
        dip_strength = 0.0
        if len(self.mids) >= 5:
            window = self.mids[-30:]
            ref = float(np.mean(window))
            hi = float(np.max(window))
            if ref > 0:
                below_avg = (ref - mid) / ref
                below_hi = (hi - mid) / hi if hi > 0 else 0.0
                dip_strength = max(below_avg * 2.0, below_hi)
                if below_avg > 0.001 or below_hi > 0.004:
                    dip = True
        if len(vols) >= 5:
            recent = np.array(vols[-10:], dtype=float)
            if recent.sum() < 0 and len(prices) >= 2 and prices[-1] < prices[0]:
                dip = True
                dip_strength = max(dip_strength, 0.002)
        if self.avg_cost is not None and mid < self.avg_cost * 0.995:
            dip = True  # averaging down feels like getting a discount

        n_orders = 0

        # Early on, cash is burning. Get invested quickly.
        if pos < self.max_pos * 0.6:
            q = min(self.max_qty, room)
            orders.append({"side": "buy", "type": "market", "qty": int(q)})
            room -= q
            n_orders += 1

        # Every dip gets bought, harder the deeper it is.
        if dip and room > 0 and n_orders < self.max_orders:
            clips = 1 + int(min(2, dip_strength / 0.003))
            for _ in range(clips):
                if room <= 0 or n_orders >= self.max_orders:
                    break
                q = min(self.max_qty, room)
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
                room -= q
                n_orders += 1

        # Otherwise, keep patient bids resting to scoop up anything cheap.
        if room > 0 and n_orders < self.max_orders:
            levels = [best_bid, best_bid - self.tick, best_bid - 3 * self.tick]
            for px in levels:
                if room <= 0 or n_orders >= self.max_orders:
                    break
                px = self._rnd(px)
                if px <= 0 or px >= best_ask:
                    continue
                q = min(self.max_qty, room, max(1, self.max_qty // 2))
                orders.append({"side": "buy", "type": "limit",
                               "price": float(px), "qty": int(q)})
                room -= q
                n_orders += 1

        # Even with no dip, drift toward fully invested now and then.
        if room > 0 and n_orders < self.max_orders and np.random.rand() < 0.15:
            q = min(3, room)
            orders.append({"side": "buy", "type": "market", "qty": int(q)})

        return orders
