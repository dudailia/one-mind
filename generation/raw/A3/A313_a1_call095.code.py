import math
import numpy as np


class Strategy:
    """
    Self-calibrating markout bandit market maker.

    Core idea: the strategy does not assume a fixed edge model. Instead it:
      1. Reconstructs its own bid/ask fills exactly from (position, cash)
         deltas, since only one resting order per side is used.
      2. Scores every fill by its forward markout (mid H steps later vs fill
         price). This captures spread earned net of adverse selection.
      3. Runs a contextual UCB bandit over quote-offset "arms". The context is
         whether a learned short-horizon drift forecast is with, against, or
         neutral to that side. The bandit learns how deep to rest in each
         regime from realized markouts.
      4. Learns the drift forecast online with decayed ridge regression on
         book-imbalance and trade-flow features. The forecast target is the
         realized mid change over the same horizon.
      5. Controls inventory with a volatility-scaled reservation skew,
         asymmetric sizing, and a forced unwind mode near the limit.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # bandit arms: extra ticks of depth beyond reservation +/- 0.5 tick
        self.arms = [0, 1, 2, 3, 5]
        n_ctx = 3
        n_arms = len(self.arms)
        self.N = np.full((n_ctx, n_arms), 2.0)
        self.S = np.full((n_ctx, n_arms), 0.5)   # optimistic prior
        self.bandit_decay = 0.999
        self.ucb_c = 0.25

        # markout horizon
        self.H = 6
        self.pending = []

        # online ridge regression for drift forecast
        self.nf = 4
        self.A = np.zeros((self.nf, self.nf))
        self.bv = np.zeros(self.nf)
        self.lam = 5.0
        self.reg_decay = 0.995
        self.beta = np.zeros(self.nf)
        self.feat_hist = []

        self.mids = []
        self.prev_pos = 0
        self.prev_cash = None
        self.prev_bid = None   # (px, qty, ctx, arm)
        self.prev_ask = None

    # ------------------------------------------------------------------ utils
    def _rt(self, x):
        return round(round(x / self.tick) * self.tick, 2)

    def _features(self, obs, mid):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq1 = float(bids[0][1]) if bids else 0.0
        aq1 = float(asks[0][1]) if asks else 0.0
        imb1 = (bq1 - aq1) / (bq1 + aq1) if (bq1 + aq1) > 0 else 0.0
        bq3 = sum(float(q) for _, q in bids[:3])
        aq3 = sum(float(q) for _, q in asks[:3])
        imb3 = (bq3 - aq3) / (bq3 + aq3) if (bq3 + aq3) > 0 else 0.0

        tv = obs.get("trade_volumes") or []
        tp = obs.get("trade_prices") or []
        flow = 0.0
        prdev = 0.0
        if len(tv) > 0:
            v = np.asarray(tv, dtype=float)
            n = len(v)
            w = 0.85 ** np.arange(n - 1, -1, -1)
            den = float(np.sum(w * np.abs(v)))
            if den > 0:
                flow = float(np.sum(w * v)) / den
        if len(tp) > 0:
            p = np.asarray(tp[-10:], dtype=float)
            # last-print location vs mid (in ticks, squashed)
            prdev = math.tanh((float(p[-1]) - mid) / self.tick / 3.0)
        return np.array([imb1, imb3, flow, prdev])

    def _infer_fills(self, pos, cash):
        if self.prev_cash is None:
            return 0, 0
        dp = pos - self.prev_pos
        dc = cash - self.prev_cash
        b = s = 0
        pb = self.prev_bid
        pa = self.prev_ask
        if pb is not None and pa is not None and pa[0] > pb[0]:
            sf = (dc + pb[0] * dp) / (pa[0] - pb[0])
            s = int(round(sf))
            s = max(0, min(pa[1], s))
            b = max(0, min(pb[1], dp + s))
        elif pb is not None:
            b = max(0, min(pb[1], dp))
        elif pa is not None:
            s = max(0, min(pa[1], -dp))
        return b, s

    def _ctx(self, side_sign, pred):
        sp = side_sign * pred
        if sp > 0.3:
            return 2
        if sp < -0.3:
            return 0
        return 1

    def _pick_arm(self, ctx):
        n = self.N[ctx]
        q = self.S[ctx] / n
        tot = float(np.sum(n))
        ucb = q + self.ucb_c * np.sqrt(math.log(tot + 1.0) / n)
        return int(np.argmax(ucb))

    # ---------------------------------------------------------------- on_tick
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        if bb is None or ba is None:
            self.prev_pos, self.prev_cash = pos, cash
            self.prev_bid = self.prev_ask = None
            return []
        bb = float(bb)
        ba = float(ba)
        if not (math.isfinite(bb) and math.isfinite(ba)) or bb <= 0 or ba <= bb:
            self.prev_pos, self.prev_cash = pos, cash
            self.prev_bid = self.prev_ask = None
            return []
        mid = 0.5 * (bb + ba)
        tick = self.tick
        spread_t = (ba - bb) / tick

        # ---- 1. fill inference -> pending markouts
        b_f, s_f = self._infer_fills(pos, cash)
        if b_f > 0 and self.prev_bid is not None:
            px, _, c, a = self.prev_bid
            self.pending.append((step - 1 + self.H, 1, px, b_f, c, a))
        if s_f > 0 and self.prev_ask is not None:
            px, _, c, a = self.prev_ask
            self.pending.append((step - 1 + self.H, -1, px, s_f, c, a))

        # ---- 2. bandit decay + mature markouts
        self.N *= self.bandit_decay
        self.S *= self.bandit_decay
        np.maximum(self.N, 0.5, out=self.N)
        if self.pending:
            keep = []
            for e in self.pending:
                if e[0] <= step:
                    val = e[1] * (mid - e[2]) / tick * e[3] / self.max_qty
                    if e[5] >= 0:
                        self.S[e[4], e[5]] += val
                else:
                    keep.append(e)
            self.pending = keep[-200:]

        # ---- 3. drift model
        x = self._features(obs, mid)
        self.feat_hist.append((mid, x))
        if len(self.feat_hist) > self.H:
            m0, x0 = self.feat_hist.pop(0)
            y = (mid - m0) / tick
            y = max(-10.0, min(10.0, y))
            self.A = self.reg_decay * self.A + np.outer(x0, x0)
            self.bv = self.reg_decay * self.bv + x0 * y
            if step % 5 == 0:
                self.beta = np.linalg.solve(self.A + self.lam * np.eye(self.nf), self.bv)
        lim = max(1.0, spread_t)
        pred = float(np.dot(self.beta, x))
        pred = max(-lim, min(lim, pred))

        # ---- 4. volatility
        self.mids.append(mid)
        if len(self.mids) > 80:
            self.mids = self.mids[-80:]
        if len(self.mids) > 5:
            d = np.diff(np.asarray(self.mids)) / tick
            vol_t = float(np.std(d))
        else:
            vol_t = 1.0
        vol_t = max(0.3, min(vol_t, 20.0))

        # ---- 5. reservation price
        inv = pos / float(self.max_pos)
        skew_t = inv * (2.0 + 2.0 * vol_t)
        r = mid + (pred - skew_t) * tick

        # ---- 6. sizes
        bid_qty = int(round(self.max_qty * min(1.0, max(0.0, 1.0 - inv))))
        ask_qty = int(round(self.max_qty * min(1.0, max(0.0, 1.0 + inv))))
        bid_qty = max(0, min(bid_qty, self.max_pos - pos, self.max_qty))
        ask_qty = max(0, min(ask_qty, self.max_pos + pos, self.max_qty))

        orders = []
        new_bid = None
        new_ask = None
        unwind_long = inv >= 0.6
        unwind_short = inv <= -0.6

        # ---- 7. bid
        if bid_qty > 0:
            if unwind_short:
                px = bb + tick if spread_t >= 2 else bb
                ctx, arm = 1, -1
                bid_qty = max(bid_qty, min(self.max_qty, -pos))
            else:
                ctx = self._ctx(1, pred)
                ai = self._pick_arm(ctx)
                arm = ai
                depth = 0.5 + self.arms[ai]
                px = math.floor(r / tick - depth + 1e-9) * tick
                if unwind_long:
                    px -= 2 * tick
            px = min(px, ba - tick)
            px = max(px, bb - 15 * tick)
            px = self._rt(px)
            if px > 0:
                orders.append({"side": "buy", "type": "limit", "price": px, "qty": int(bid_qty)})
                new_bid = (px, int(bid_qty), ctx, arm)
                if arm >= 0:
                    self.N[ctx, arm] += 1.0

        # ---- 8. ask
        if ask_qty > 0:
            if unwind_long:
                px = ba - tick if spread_t >= 2 else ba
                ctx, arm = 1, -1
                ask_qty = max(ask_qty, min(self.max_qty, pos))
            else:
                ctx = self._ctx(-1, pred)
                ai = self._pick_arm(ctx)
                arm = ai
                depth = 0.5 + self.arms[ai]
                px = math.ceil(r / tick + depth - 1e-9) * tick
                if unwind_short:
                    px += 2 * tick
            px = max(px, bb + tick)
            px = min(px, ba + 15 * tick)
            px = self._rt(px)
            if new_bid is not None and px <= new_bid[0]:
                px = self._rt(new_bid[0] + tick)
            orders.append({"side": "sell", "type": "limit", "price": px, "qty": int(ask_qty)})
            new_ask = (px, int(ask_qty), ctx, arm)
            if arm >= 0:
                self.N[ctx, arm] += 1.0

        self.prev_bid = new_bid
        self.prev_ask = new_ask
        self.prev_pos = pos
        self.prev_cash = cash
        return orders[: self.max_orders]
