# Strategy: Trades multi-level order flow imbalance computed from step-to-step changes in visible book depth, steering position toward a target proportional to the normalized imbalance signal, with drawdown-based risk scaling and an activity floor.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_bids = None
        self.prev_asks = None
        self.level_w = [1.0, 0.6, 0.4, 0.25, 0.15]

        self.depth_ema = None
        self.sig_fast = 0.0
        self.sig_slow = 0.0
        self.var_ema = 1e-4

        self.prev_position = None
        self.idle_steps = 0

        self.peak_equity = None
        self.risk_scale = 1.0
        self.last_dir = 1

    def _level_ofi(self, pb, qb, ppb, pqb, pa, qa, ppa, pqa):
        # Cont-style order flow imbalance for one book level
        if pb > ppb + 1e-9:
            eb = qb
        elif pb < ppb - 1e-9:
            eb = -pqb
        else:
            eb = qb - pqb
        if pa < ppa - 1e-9:
            ea = qa
        elif pa > ppa + 1e-9:
            ea = -pqa
        else:
            ea = qa - pqa
        return eb - ea

    def _compute_ofi(self, bids, asks):
        if self.prev_bids is None or not bids or not asks or not self.prev_bids or not self.prev_asks:
            return 0.0
        n = min(len(bids), len(asks), len(self.prev_bids), len(self.prev_asks), len(self.level_w))
        total = 0.0
        for i in range(n):
            pb, qb = bids[i]
            pa, qa = asks[i]
            ppb, pqb = self.prev_bids[i]
            ppa, pqa = self.prev_asks[i]
            total += self.level_w[i] * self._level_ofi(
                float(pb), float(qb), float(ppb), float(pqb),
                float(pa), float(qa), float(ppa), float(pqa))
        return total

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        bids = [(float(p), float(q)) for p, q in (obs.get("bids") or [])]
        asks = [(float(p), float(q)) for p, q in (obs.get("asks") or [])]
        position = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)

        # --- activity tracking ---
        if self.prev_position is None or position != self.prev_position:
            self.idle_steps = 0
        else:
            self.idle_steps += 1
        self.prev_position = position

        # --- depth-change signal ---
        ofi = self._compute_ofi(bids, asks)
        vis = 0.0
        cnt = 0
        for _, q in bids:
            vis += q
            cnt += 1
        for _, q in asks:
            vis += q
            cnt += 1
        avg_depth = vis / cnt if cnt > 0 else 1.0
        if self.depth_ema is None:
            self.depth_ema = max(avg_depth, 1.0)
        else:
            self.depth_ema = 0.95 * self.depth_ema + 0.05 * max(avg_depth, 1.0)

        x = ofi / (self.depth_ema + 1e-9)
        self.sig_fast = 0.6 * self.sig_fast + 0.4 * x
        self.sig_slow = 0.9 * self.sig_slow + 0.1 * x
        self.var_ema = 0.97 * self.var_ema + 0.03 * x * x
        sd = math.sqrt(max(self.var_ema, 1e-8))
        z = (0.7 * self.sig_fast + 0.3 * self.sig_slow) / sd

        self.prev_bids = bids
        self.prev_asks = asks

        if not bids or not asks or mid <= 0 or best_bid <= 0 or best_ask <= 0:
            return []

        # --- risk control: drawdown scaling ---
        equity = cash + position * mid
        if self.peak_equity is None:
            self.peak_equity = equity
        self.peak_equity = max(self.peak_equity, equity)
        dd = self.peak_equity - equity
        dd_limit = 0.02 * mid * self.max_pos
        if dd > dd_limit:
            self.risk_scale = max(0.3, self.risk_scale * 0.9)
            self.peak_equity = equity  # reset reference after de-risking
        else:
            self.risk_scale = min(1.0, self.risk_scale + 0.005)

        # wide spread -> be more cautious
        spread = best_ask - best_bid
        spread_ticks = spread / self.tick if self.tick > 0 else 1.0
        spread_scale = 1.0 if spread_ticks <= 3 else max(0.4, 3.0 / spread_ticks)

        cap = self.max_pos * self.risk_scale * spread_scale
        target = int(round(max(-1.0, min(1.0, z / 1.5)) * cap))
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - position
        orders = []

        # band guard using recent trades as proxy for reference price
        tp = obs.get("trade_prices") or []
        ref = float(np.mean(tp)) if len(tp) > 0 else mid
        hi_band = ref * 1.049
        lo_band = ref * 0.951

        def buy(q):
            q = min(self.max_qty, q, self.max_pos - position)
            if q > 0:
                px = round(min(best_ask, hi_band) / self.tick) * self.tick
                orders.append({"side": "buy", "type": "limit", "price": round(px, 2), "qty": int(q)})

        def sell(q):
            q = min(self.max_qty, q, self.max_pos + position)
            if q > 0:
                px = round(max(best_bid, lo_band) / self.tick) * self.tick
                orders.append({"side": "sell", "type": "limit", "price": round(px, 2), "qty": int(q)})

        threshold = 3
        if abs(diff) >= threshold or (abs(diff) >= 1 and self.idle_steps >= 1):
            if diff > 0:
                buy(diff)
                self.last_dir = 1
            else:
                sell(-diff)
                self.last_dir = -1
        elif self.idle_steps >= 2:
            # activity floor: small trade in direction of depth signal
            if z > 0.05:
                d = 1
            elif z < -0.05:
                d = -1
            elif position != 0:
                d = -1 if position > 0 else 1
            else:
                d = -self.last_dir
            if d > 0 and position >= self.max_pos:
                d = -1
            if d < 0 and position <= -self.max_pos:
                d = 1
            q = 2
            if d > 0:
                buy(q)
            else:
                sell(q)
            self.last_dir = d

        return orders[: self.max_orders]
