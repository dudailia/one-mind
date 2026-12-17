# Strategy: Size-segmented flow divergence: it builds a target position from the persistence of large-trade signed flow relative to small-trade flow (smart vs. retail accumulation), holds that direction for roughly 50-300 steps with hysteresis, a volatility stop and a max-hold cap, and keeps tracking the target with small passive quotes and market corrections.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_trades = []
        self.size_hist = []
        self.size_cap = 400

        # size-segmented flow persistence
        self.a_flow = 1.0 / 80.0
        self.L = 0.0
        self.S = 0.0
        self.absL = 1e-9
        self.absS = 1e-9

        # smoothed divergence signal and its scale
        self.sig = 0.0
        self.a_sig = 1.0 / 40.0
        self.sig_var = 1e-6
        self.a_var = 1.0 / 300.0

        # volatility
        self.last_mid = None
        self.sigma = 0.0
        self.sigma_slow = 0.0

        # position state
        self.dir = 0
        self.entry_step = 0
        self.entry_price = 0.0
        self.block_dir = 0
        self.block_until = -1
        self.n = 0

        self.min_hold = 50
        self.max_hold = 300
        self.warmup = 60

    def _new_trades(self, prices, vols):
        C = list(zip(prices, vols))
        P = self.prev_trades
        c = len(C)
        p = len(P)
        m = c
        for mt in range(0, c + 1):
            ov = c - mt
            if ov == 0:
                m = c
                break
            if ov <= p and C[:ov] == P[p - ov:]:
                m = mt
                break
        self.prev_trades = C
        return C[c - m:] if m > 0 else []

    def _rt(self, x):
        return round(round(x / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        self.n += 1
        step = obs.get("step", self.n)
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))
        if mid is None or not (mid > 0) or math.isnan(mid):
            return []

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if bb is None or not (bb > 0):
            bb = mid - self.tick
        if ba is None or not (ba > 0):
            ba = mid + self.tick

        # ---- volatility ----
        if self.last_mid is not None:
            d = abs(mid - self.last_mid)
            if self.sigma == 0.0:
                self.sigma = d
                self.sigma_slow = d
            self.sigma += (d - self.sigma) / 50.0
            self.sigma_slow += (d - self.sigma_slow) / 500.0
        self.last_mid = mid

        # ---- new trades, segmented by size ----
        prices = obs.get("trade_prices") or []
        vols = obs.get("trade_volumes") or []
        k = min(len(prices), len(vols))
        new = self._new_trades(list(prices[-k:]) if k else [], list(vols[-k:]) if k else [])
        for _, v in new:
            self.size_hist.append(abs(v))
        if len(self.size_hist) > self.size_cap:
            self.size_hist = self.size_hist[-self.size_cap:]

        lf = 0.0
        sf = 0.0
        if new:
            if len(self.size_hist) >= 30:
                thr = float(np.percentile(self.size_hist, 70))
            else:
                thr = float(np.median(self.size_hist)) if self.size_hist else 0.0
            for _, v in new:
                if abs(v) >= thr and abs(v) > 0:
                    lf += v
                else:
                    sf += v

        a = self.a_flow
        self.L += a * (lf - self.L)
        self.S += a * (sf - self.S)
        self.absL += a * (abs(lf) - self.absL)
        self.absS += a * (abs(sf) - self.absS)
        Ln = self.L / (self.absL + 1e-9)
        Sn = self.S / (self.absS + 1e-9)
        raw = Ln - 0.5 * Sn

        self.sig += self.a_sig * (raw - self.sig)
        self.sig_var += self.a_var * (self.sig * self.sig - self.sig_var)
        z = self.sig / math.sqrt(self.sig_var + 1e-12)

        # ---- direction state machine ----
        if self.n > self.warmup:
            if self.dir != 0:
                held = step - self.entry_step
                adverse = (self.entry_price - mid) * self.dir
                stop_dist = max(6 * self.tick, 30.0 * max(self.sigma, self.tick * 0.2))
                exit_reason = None
                if adverse > stop_dist:
                    exit_reason = "stop"
                elif held >= self.max_hold:
                    exit_reason = "time"
                elif held >= self.min_hold and z * self.dir < -0.3:
                    exit_reason = "reverse"
                if exit_reason is not None:
                    if exit_reason != "reverse":
                        self.block_dir = self.dir
                        self.block_until = step + 40
                    self.dir = 0
            if self.dir == 0:
                cand = 0
                if z > 1.0:
                    cand = 1
                elif z < -1.0:
                    cand = -1
                if cand != 0 and not (cand == self.block_dir and step < self.block_until):
                    self.dir = cand
                    self.entry_step = step
                    self.entry_price = mid

        # ---- target position ----
        if self.dir != 0:
            vs = 1.0
            if self.sigma > 0 and self.sigma_slow > 0:
                vs = min(1.5, max(0.5, self.sigma_slow / self.sigma))
            mag = self.max_pos * (0.45 + 0.35 * min(1.0, abs(z) / 3.0)) * vs
            target = int(self.dir * min(self.max_pos, round(mag)))
        else:
            target = 0

        diff = target - pos
        orders = []

        # market corrections for meaningful deviations
        if abs(diff) >= 3:
            q = min(self.max_qty, abs(diff))
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)})
            diff -= q if diff > 0 else -q

        # passive quotes skewed toward the target
        bq = 2
        sq = 2
        if diff > 0:
            bq += min(diff, 4)
            sq = 1
        elif diff < 0:
            sq += min(-diff, 4)
            bq = 1
        if pos + bq > self.max_pos:
            bq = max(0, self.max_pos - pos)
        if pos - sq < -self.max_pos:
            sq = max(0, pos + self.max_pos)
        bp = self._rt(bb)
        sp = self._rt(ba)
        if sp <= bp:
            sp = self._rt(bp + self.tick)
        if bq > 0 and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit", "price": bp, "qty": int(min(bq, self.max_qty))})
        if sq > 0 and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit", "price": sp, "qty": int(min(sq, self.max_qty))})

        return orders
