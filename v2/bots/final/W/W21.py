# Strategy: Regime-conditional drift learner that classifies each step by market condition (spread tight/normal/wide, 5-level depth thin/thick, fast-vs-slow volatility calm/excited, and the sign of the slow 30-step trend), learns with decaying statistics the vol-normalized 15-step forward return that followed each regime relative to the global drift, removes any loading on the short 3-step mid move via a rolling regression, and steps its position toward the resulting t-statistic-scaled target.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.H = 15                     # forward learning horizon
        self.L = 30                     # slow trend lookback for the sign bit
        self.n_states = 24              # 3 spread x 2 depth x 2 vol x 2 slow-trend
        self.decay = 0.996
        self.prior = 8.0

        self.s_sum = np.zeros(self.n_states)
        self.s_sq = np.zeros(self.n_states)
        self.s_cnt = np.zeros(self.n_states)
        self.g_mean = 0.0

        self.mids = []
        self.states = []
        self.vol_fast = None
        self.vol_slow = None
        self.spread_ema = None
        self.depth_ema = None

        # rolling regression of signal on 3-step move (to strip it out)
        self.cxy = 0.0
        self.cxx = 1.0

        self.last_pos = 0
        self.idle = 0

    def _state(self, spread, depth):
        if self.spread_ema is None or self.depth_ema is None or self.vol_slow is None:
            return -1
        if len(self.mids) <= self.L:
            return -1
        if spread < 0.9 * self.spread_ema:
            sp = 0
        elif spread > 1.15 * self.spread_ema:
            sp = 2
        else:
            sp = 1
        dp = 1 if depth > self.depth_ema else 0
        vr = 1 if self.vol_fast > 1.1 * self.vol_slow else 0
        tr = 1 if self.mids[-1] >= self.mids[-1 - self.L] else 0
        return ((sp * 2 + dp) * 2 + vr) * 2 + tr

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0) or 0.0)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)
        spread = float(obs.get("spread", 0.0) or 0.0)

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        if mid <= 0 or not math.isfinite(mid):
            return []

        # volatility baselines
        if self.mids:
            a = abs(mid - self.mids[-1])
            a = max(a, 0.5 * self.tick)
            if self.vol_fast is None:
                self.vol_fast = a
                self.vol_slow = a
            else:
                self.vol_fast = 0.8 * self.vol_fast + 0.2 * a
                self.vol_slow = 0.98 * self.vol_slow + 0.02 * a

        # spread and depth baselines
        if spread > 0 and math.isfinite(spread):
            self.spread_ema = spread if self.spread_ema is None else 0.97 * self.spread_ema + 0.03 * spread
        depth = 0.0
        try:
            for lv in bids[:5]:
                depth += float(lv[1])
            for lv in asks[:5]:
                depth += float(lv[1])
        except Exception:
            depth = 0.0
        if depth > 0:
            self.depth_ema = depth if self.depth_ema is None else 0.97 * self.depth_ema + 0.03 * depth

        self.mids.append(mid)
        maxlen = max(self.H, self.L) + 3
        if len(self.mids) > maxlen:
            self.mids.pop(0)

        state = self._state(spread, depth)
        self.states.append(state)
        if len(self.states) > self.H + 2:
            self.states.pop(0)

        # learn: regime H steps ago -> realized forward return now
        if len(self.states) > self.H and len(self.mids) > self.H and self.vol_slow:
            old = self.states[-1 - self.H]
            if old >= 0:
                r = (mid - self.mids[-1 - self.H]) / (self.vol_slow * math.sqrt(self.H))
                r = max(-5.0, min(5.0, r))
                self.g_mean = 0.997 * self.g_mean + 0.003 * r
                x = r - self.g_mean
                self.s_sum[old] = self.decay * self.s_sum[old] + x
                self.s_sq[old] = self.decay * self.s_sq[old] + x * x
                self.s_cnt[old] = self.decay * self.s_cnt[old] + 1.0

        # raw signal from learned regime t-statistic
        sig = 0.0
        if state >= 0:
            sm = self.s_sum[state]
            sq = self.s_sq[state]
            cnt = self.s_cnt[state]
            tstat = sm / math.sqrt(sq + self.prior)
            conf = cnt / (cnt + self.prior)
            sig = math.tanh(tstat / 1.0) * (0.4 + 0.6 * conf)

        # strip out loading on the short 3-step move
        z3 = 0.0
        if len(self.mids) > 3 and self.vol_slow:
            z3 = (mid - self.mids[-4]) / (self.vol_slow * math.sqrt(3.0))
            z3 = max(-4.0, min(4.0, z3))
        self.cxy = 0.99 * self.cxy + 0.01 * sig * z3
        self.cxx = 0.99 * self.cxx + 0.01 * z3 * z3
        beta = self.cxy / max(self.cxx, 1e-6)
        sig_adj = sig - beta * z3
        sig_adj = max(-1.0, min(1.0, sig_adj))

        lim = int(0.85 * self.max_pos)
        target = int(round(max(-lim, min(lim, 0.85 * self.max_pos * sig_adj))))

        gap = target - pos
        orders = []
        valid_book = best_bid > 0 and best_ask > best_bid

        if gap == 0:
            if self.idle >= 2:
                # nudge to stay engaged: small step toward flat or a token unit
                side = "sell" if pos > 0 else "buy"
                if abs(pos) < self.max_pos:
                    orders.append({"side": side, "type": "market", "qty": 1})
            return orders

        side = "buy" if gap > 0 else "sell"
        ag = abs(gap)

        if ag >= 3 or self.idle >= 2 or not valid_book:
            qty = min(self.max_qty, max(1, int(math.ceil(ag * 0.5))))
            orders.append({"side": side, "type": "market", "qty": int(qty)})
            rem = ag - qty
            if rem > 0 and valid_book:
                px = best_bid if side == "buy" else best_ask
                orders.append({"side": side, "type": "limit",
                               "price": round(px, 2),
                               "qty": int(min(self.max_qty, rem))})
        else:
            if side == "buy":
                px = best_bid + self.tick if spread > 2.5 * self.tick else best_bid
                px = min(px, best_ask - self.tick)
            else:
                px = best_ask - self.tick if spread > 2.5 * self.tick else best_ask
                px = max(px, best_bid + self.tick)
            orders.append({"side": side, "type": "limit",
                           "price": round(px, 2), "qty": int(min(self.max_qty, ag))})

        return orders[: self.max_orders]
