# Strategy: Online tick-pattern Markov trader that learns, per recent mid-tick sign pattern and spread state, the expected 3-step forward move, enters only when that conditional edge is statistically significant and beats the spread, and exits by fast decay, stop, or a 10-step hard time limit.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.H = 3                  # forward horizon (steps) the pattern model predicts
        self.lam = 0.997            # per-state forgetting factor
        self.n_states = 54          # 27 sign patterns x 2 spread regimes
        self.n = np.zeros(self.n_states)
        self.s1 = np.zeros(self.n_states)
        self.s2 = np.zeros(self.n_states)

        self.mids = []
        self.states = []
        self.signs = []
        self.spread_ema = None

        self.entry_step = None
        self.entry_price = None
        self.entry_dir = 0
        self.cooldown = 0
        self.max_hold = 10
        self.size_cap = 80

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _valid(self, x):
        return x is not None and isinstance(x, (int, float)) and not math.isnan(x) and x > 0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        step = int(obs.get("step", 0))
        mid = obs.get("mid")
        if not self._valid(mid):
            return []
        mid = float(mid)
        tick = self.tick
        pos = int(obs.get("position", 0))

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._valid(bb):
            bb = mid - tick
        if not self._valid(ba):
            ba = mid + tick
        bb = float(bb)
        ba = float(ba)
        spread = max(ba - bb, tick)

        if self.spread_ema is None:
            self.spread_ema = spread
        else:
            self.spread_ema = 0.98 * self.spread_ema + 0.02 * spread
        wide = 1 if spread > 1.2 * self.spread_ema + 1e-12 else 0

        # tick sign sequence
        if self.mids:
            d = mid - self.mids[-1]
            sg = 1 if d > 0.5 * tick else (-1 if d < -0.5 * tick else 0)
            self.signs.append(sg)
            if len(self.signs) > 10:
                self.signs.pop(0)
        self.mids.append(mid)

        state = None
        if len(self.signs) >= 3:
            s = self.signs
            state = (s[-1] + 1) * 9 + (s[-2] + 1) * 3 + (s[-3] + 1) + 27 * wide
        self.states.append(state)

        # learn: realised H-step forward move for the state seen H steps ago
        H = self.H
        if len(self.mids) > H:
            past_state = self.states[-1 - H]
            if past_state is not None:
                r = (mid - self.mids[-1 - H]) / tick
                lam = self.lam
                self.n[past_state] = self.n[past_state] * lam + 1.0
                self.s1[past_state] = self.s1[past_state] * lam + r
                self.s2[past_state] = self.s2[past_state] * lam + r * r

        if len(self.mids) > 60:
            self.mids = self.mids[-40:]
            self.states = self.states[-40:]

        # track holding episode
        pdir = 1 if pos > 0 else (-1 if pos < 0 else 0)
        if pdir == 0:
            self.entry_dir = 0
            self.entry_step = None
            self.entry_price = None
        elif pdir != self.entry_dir:
            self.entry_dir = pdir
            self.entry_step = step
            self.entry_price = mid

        if self.cooldown > 0:
            self.cooldown -= 1

        # prediction
        edge = 0.0
        tstat = 0.0
        if state is not None and self.n[state] > 8:
            nn = self.n[state]
            m = self.s1[state] / nn
            var = max(self.s2[state] / nn - m * m, 0.25)
            tot_n = self.n.sum()
            m0 = self.s1.sum() / tot_n if tot_n > 0 else 0.0
            edge = m - 0.5 * m0
            tstat = edge / math.sqrt(var / nn)

        cost_ticks = 0.5 * spread / tick
        forced = False

        if self.cooldown == 0 and abs(edge) > 0.4 * cost_ticks and abs(tstat) > 1.0:
            sgn = 1 if edge > 0 else -1
            size = int(min(self.size_cap, 18.0 * (abs(tstat) - 0.6) + 5))
            tgt = sgn * max(size, 5)
            # don't extend an episode that is already old in the same direction
            if pdir == sgn and self.entry_step is not None and step - self.entry_step >= self.max_hold - 3:
                tgt = int(pos * 0.5)
        else:
            tgt = int(pos * 0.5)

        # time stop
        if pdir != 0 and self.entry_step is not None and step - self.entry_step >= self.max_hold:
            tgt = 0
            forced = True
            self.cooldown = 2

        # adverse-move stop
        if pdir != 0 and self.entry_price is not None:
            adverse = (self.entry_price - mid) * pdir / tick
            if adverse > max(4.0, 2.0 * spread / tick):
                tgt = 0
                forced = True
                self.cooldown = 3

        tgt = max(-self.max_pos, min(self.max_pos, tgt))
        diff = tgt - pos
        if diff == 0:
            return []

        aggressive = forced or abs(diff) >= 4 or tgt == 0
        orders = []
        side = "buy" if diff > 0 else "sell"
        if aggressive:
            price = self._rp(ba) if diff > 0 else self._rp(bb)
        else:
            price = self._rp(bb) if diff > 0 else self._rp(ba)

        remaining = abs(diff)
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "limit", "price": price, "qty": int(q)})
            remaining -= q
        return orders
