import math
import numpy as np


class Strategy:
    """
    Corporate share buyback desk.
    "I buy when others want out, and I never sell."

    - Buy only. Never sell, never go short.
    - Never pay above a fixed price ceiling set from the reference price at the start.
    - Never take more than a small share of observed market volume.
    - Be patient: rest bids on weakness, and cross the spread only when
      sellers are clearly flushing the price well below the ceiling.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Mandate parameters
        self.warmup = 20                 # steps spent observing before buying
        self.ceiling_mult = 1.02         # board ceiling: 2% above reference
        self.participation = 0.20        # max share of market volume we take
        self.max_per_step = 6            # hard cap per step, like a daily cap
        self.max_budget_carry = 25       # unused allowance does not pile up forever

        # State
        self.ref_samples = []
        self.ceiling = None
        self.prev_trades = []
        self.budget = 0.0
        self.last_pos = 0
        self.ema_fast = None
        self.ema_slow = None
        self.flow_ema = 0.0

    # --- helpers -----------------------------------------------------------

    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        self.prev_trades = cur
        if not prev:
            return cur
        n_prev = len(prev)
        n_cur = len(cur)
        # Find the largest shift k so prev[k:] matches the start of cur
        for k in range(0, n_prev + 1):
            overlap = n_prev - k
            if overlap > n_cur:
                continue
            if overlap == 0:
                return cur
            if prev[k:] == cur[:overlap]:
                return cur[overlap:]
        return cur

    def _round_down(self, p):
        return math.floor(p / self.tick + 1e-9) * self.tick

    # --- main --------------------------------------------------------------

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = obs.get("step", 0)
        mid = obs.get("mid")
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        prices = list(obs.get("trade_prices", []) or [])
        vols = list(obs.get("trade_volumes", []) or [])

        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []

        # Market volume since last step -> participation allowance
        new = self._new_trades(prices, vols)
        new_vol = float(sum(abs(v) for _, v in new))
        signed_new = float(sum(v for _, v in new))

        # Moving references
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
        self.ema_fast += 0.25 * (mid - self.ema_fast)
        self.ema_slow += 0.04 * (mid - self.ema_slow)
        self.flow_ema += 0.2 * (signed_new - self.flow_ema)

        # Board ceiling, fixed after the observation window
        if self.ceiling is None:
            self.ref_samples.append(mid)
            if prices:
                w = np.abs(np.array(vols, dtype=float))
                if w.sum() > 0:
                    self.ref_samples.append(float(np.dot(np.array(prices, dtype=float), w) / w.sum()))
            if step + 1 >= self.warmup:
                ref = float(np.median(self.ref_samples))
                self.ceiling = self._round_down(ref * self.ceiling_mult)
            return []

        # Participation budget: earn a fraction of market volume, spend on fills
        filled = max(0, pos - self.last_pos)
        self.last_pos = pos
        self.budget += self.participation * new_vol - filled
        self.budget = max(-10.0, min(self.budget, float(self.max_budget_carry)))

        room = self.max_pos - pos
        if room <= 0:
            return []

        allowance = int(math.floor(self.budget))
        allowance = min(allowance, self.max_per_step, room)
        if allowance <= 0:
            return []

        if best_bid is None or best_ask is None or not np.isfinite(best_bid) or not np.isfinite(best_ask):
            return []

        ceiling = self.ceiling
        if best_bid > ceiling and mid > ceiling:
            return []  # too rich, stand aside

        # Weakness signals
        weak_trend = self.ema_fast < self.ema_slow
        below_avg = mid < self.ema_slow
        sellers = self.flow_ema < 0
        discount = (ceiling - mid) / ceiling  # how far below the ceiling

        weakness = int(weak_trend) + int(below_avg) + int(sellers)

        orders = []

        # Strong weakness, well under ceiling: take a little liquidity from sellers
        if weakness >= 3 and discount > 0.01 and best_ask <= ceiling:
            q = min(allowance // 2, self.max_qty)
            if q > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(self._round_down(min(best_ask, ceiling)), 2),
                               "qty": int(q)})
                allowance -= q

        if allowance <= 0:
            return orders

        # Patient resting bids, scaled by how weak the tape is
        if weakness == 0:
            # Price is firm: only a small, deep bid
            levels = [(best_bid - 2 * self.tick, min(allowance, 2))]
        elif weakness == 1:
            levels = [(best_bid - self.tick, min(allowance, 3))]
        else:
            q1 = int(math.ceil(allowance * 0.6))
            q2 = allowance - q1
            levels = [(best_bid, q1)]
            if q2 > 0:
                levels.append((best_bid - self.tick, q2))

        for px, q in levels:
            if len(orders) >= self.max_orders:
                break
            px = self._round_down(min(px, ceiling))
            if px <= 0 or q <= 0:
                continue
            if px >= best_ask:
                px = self._round_down(best_ask - self.tick)
            q = int(min(q, self.max_qty))
            if q <= 0 or px <= 0:
                continue
            orders.append({"side": "buy", "type": "limit", "price": round(px, 2), "qty": q})

        return orders
