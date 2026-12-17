# Strategy: Pattern-memory trader that encodes each step as a discrete state (signs of the last three mid-price ticks plus a wide/narrow spread flag), learns with decaying per-state statistics the vol-normalized 5-step forward return that historically followed each state, and steps toward a position proportional to the learned t-statistic of the current state.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.H = 5                      # forward horizon for learning
        self.n_states = 54              # 27 tick patterns x 2 spread regimes
        self.decay = 0.993              # per-update decay of state stats
        self.prior = 6.0                # shrinkage pseudo-count

        self.s_sum = np.zeros(self.n_states)
        self.s_sq = np.zeros(self.n_states)
        self.s_cnt = np.zeros(self.n_states)
        self.g_mean = 0.0               # global drift of normalized fwd returns

        self.mids = []
        self.states = []
        self.signs = []
        self.vol = None
        self.spread_ema = None
        self.last_pos = 0
        self.idle = 0

    def _sign(self, dm):
        eps = 0.25 * self.tick
        if dm > eps:
            return 2
        if dm < -eps:
            return 0
        return 1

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

        # volatility and spread baselines
        if self.mids:
            dm = mid - self.mids[-1]
            a = abs(dm)
            if self.vol is None:
                self.vol = max(a, self.tick)
            else:
                self.vol = 0.97 * self.vol + 0.03 * max(a, 0.5 * self.tick)
            self.signs.append(self._sign(dm))
            if len(self.signs) > 3:
                self.signs.pop(0)
        if spread > 0 and math.isfinite(spread):
            if self.spread_ema is None:
                self.spread_ema = spread
            else:
                self.spread_ema = 0.98 * self.spread_ema + 0.02 * spread
        self.mids.append(mid)
        if len(self.mids) > self.H + 2:
            self.mids.pop(0)

        # current state
        state = -1
        if len(self.signs) == 3:
            wide = 1 if (self.spread_ema is not None and spread > self.spread_ema * 1.05) else 0
            s = self.signs
            state = s[0] * 9 + s[1] * 3 + s[2] + 27 * wide
        self.states.append(state)
        if len(self.states) > self.H + 2:
            self.states.pop(0)

        # learn: state H steps ago -> forward return realized now
        if len(self.states) > self.H and len(self.mids) > self.H and self.vol:
            old_state = self.states[-1 - self.H]
            if old_state >= 0:
                r = (mid - self.mids[-1 - self.H]) / (self.vol * math.sqrt(self.H))
                r = max(-5.0, min(5.0, r))
                self.g_mean = 0.995 * self.g_mean + 0.005 * r
                x = r - self.g_mean
                k = old_state
                self.s_sum[k] = self.decay * self.s_sum[k] + x
                self.s_sq[k] = self.decay * self.s_sq[k] + x * x
                self.s_cnt[k] = self.decay * self.s_cnt[k] + 1.0

        # target from learned t-statistic of current state
        target = 0.0
        if state >= 0:
            sm = self.s_sum[state]
            sq = self.s_sq[state]
            cnt = self.s_cnt[state]
            tstat = sm / math.sqrt(sq + self.prior)
            conf = cnt / (cnt + self.prior)
            target = 0.8 * self.max_pos * math.tanh(tstat / 1.2) * (0.4 + 0.6 * conf)
        lim = int(0.85 * self.max_pos)
        target = int(round(max(-lim, min(lim, target))))

        gap = target - pos
        orders = []
        if gap == 0:
            # small passive two-sided presence keeps us engaged without directional bias
            if best_bid > 0 and best_ask > best_bid and self.idle >= 2:
                if pos < self.max_pos:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(best_bid, 2), "qty": 1})
                if pos > -self.max_pos:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(best_ask, 2), "qty": 1})
            return orders

        side = "buy" if gap > 0 else "sell"
        ag = abs(gap)

        if ag >= 4 or self.idle >= 3:
            qty = min(self.max_qty, max(1, int(math.ceil(ag * 0.5))))
            orders.append({"side": side, "type": "market", "qty": int(qty)})
            rem = ag - qty
            if rem > 0 and best_bid > 0 and best_ask > 0:
                px = best_bid if side == "buy" else best_ask
                orders.append({"side": side, "type": "limit",
                               "price": round(px, 2),
                               "qty": int(min(self.max_qty, rem))})
        else:
            if best_bid > 0 and best_ask > best_bid:
                if side == "buy":
                    px = best_bid + self.tick if spread > 2.5 * self.tick else best_bid
                    px = min(px, best_ask - self.tick)
                else:
                    px = best_ask - self.tick if spread > 2.5 * self.tick else best_ask
                    px = max(px, best_bid + self.tick)
                orders.append({"side": side, "type": "limit",
                               "price": round(px, 2), "qty": int(min(self.max_qty, ag))})
            else:
                orders.append({"side": side, "type": "market",
                               "qty": int(min(self.max_qty, ag))})

        return orders[: self.max_orders]
