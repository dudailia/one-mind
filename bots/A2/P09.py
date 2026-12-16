import math
import numpy as np


class Strategy:
    """
    Co-located book-pressure sniper.

    Takes liquidity only on a "vacuum": one side's touch has been drained
    while the other side is stacked. Each step is treated as one heartbeat.
    It enters with a marketable limit sized to what sits on the thin touch,
    so it never walks the book. A self-calibrating regression maps the
    pressure score to forward ticks, and the strategy only fires when the
    predicted move pays for crossing. A position should be gone within a
    few beats, and a flip in pressure dumps it at once.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Heartbeat parameters
        self.H = 3                # calibration horizon (steps)
        self.max_hold = 4         # hard time stop
        self.stop_ticks = 3.0     # hard price stop
        self.trade_cap = 30       # moderate size per trade
        self.flip_th = 0.15       # pressure flip that forces an exit

        # Book memory
        self.prev_bb = None
        self.prev_ba = None
        self.prev_bq = 0.0
        self.prev_aq = 0.0
        self.top_bq_hist = []
        self.top_aq_hist = []
        self.depth_hist = []
        self.score_hist = []

        # Online calibration: forward mid move ~ beta * score
        self.pending = []
        self.Sxx = 0.0
        self.Sxy = 0.0
        self.n_cal = 0
        self.lam = 0.995

        # Position / PnL tracking
        self.last_pos = 0
        self.last_cash = None
        self.flat_cash = None
        self.entry_step = -1
        self.entry_px = 0.0
        self.cooldown_until = -1
        self.edge_mult = 1.0

    # ------------------------------------------------------------------ utils
    def _push(self, lst, v, n):
        lst.append(v)
        if len(lst) > n:
            del lst[0]

    def _chunks(self, side, qty, otype, price=None):
        orders = []
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(self.max_q, qty)
            o = {"side": side, "type": otype, "qty": int(q)}
            if otype == "limit":
                o["price"] = round(float(price), 2)
            orders.append(o)
            qty -= q
        return orders

    def _flatten_market(self, pos):
        side = "sell" if pos > 0 else "buy"
        return self._chunks(side, abs(pos), "market")

    # --------------------------------------------------------------- features
    def _features(self, obs):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb, bq = float(bids[0][0]), float(bids[0][1])
        ba, aq = float(asks[0][0]), float(asks[0][1])

        # Exponentially weighted depth imbalance across levels
        wb = 0.0
        wa = 0.0
        for i, (p, q) in enumerate(bids[:5]):
            wb += float(q) * math.exp(-0.6 * i)
        for i, (p, q) in enumerate(asks[:5]):
            wa += float(q) * math.exp(-0.6 * i)
        depth_imb = (wb - wa) / (wb + wa) if (wb + wa) > 0 else 0.0

        touch_imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        # Queue-depletion order flow at the touch
        ofi = 0.0
        if self.prev_bb is not None:
            if bb >= self.prev_bb:
                ofi += bq
            if bb <= self.prev_bb:
                ofi -= self.prev_bq
            if ba <= self.prev_ba:
                ofi -= aq
            if ba >= self.prev_ba:
                ofi += self.prev_aq
        tot_depth = sum(float(q) for _, q in bids[:5]) + sum(float(q) for _, q in asks[:5])
        self._push(self.depth_hist, tot_depth, 100)
        avg_touch = max(1.0, float(np.mean(self.depth_hist)) / 10.0)
        ofi_n = math.tanh(ofi / (2.0 * avg_touch))

        # Aggressor flow from the tape, recent prints only
        tv = obs.get("trade_volumes") or []
        recent = tv[-10:]
        sa = sum(abs(v) for v in recent)
        flow = (sum(recent) / sa) if sa > 0 else 0.0

        score = 0.35 * depth_imb + 0.25 * touch_imb + 0.25 * ofi_n + 0.15 * flow

        # Vacuum detection: thin touch vs. its own recent norm, heavy opposite side
        self._push(self.top_bq_hist, bq, 100)
        self._push(self.top_aq_hist, aq, 100)
        med_bq = max(1.0, float(np.median(self.top_bq_hist)))
        med_aq = max(1.0, float(np.median(self.top_aq_hist)))
        ask_thin = aq < 0.6 * med_aq and wb > 1.5 * wa
        bid_thin = bq < 0.6 * med_bq and wa > 1.5 * wb

        self.prev_bb, self.prev_ba = bb, ba
        self.prev_bq, self.prev_aq = bq, aq
        return score, bb, ba, bq, aq, ask_thin, bid_thin

    # ------------------------------------------------------------ calibration
    def _calibrate(self, step, score, mid):
        self.pending.append((step + self.H, score, mid))
        while self.pending and self.pending[0][0] <= step:
            _, s0, m0 = self.pending.pop(0)
            dy = mid - m0
            self.Sxx = self.lam * self.Sxx + s0 * s0
            self.Sxy = self.lam * self.Sxy + s0 * dy
            self.n_cal += 1

    def _beta(self):
        if self.n_cal < 50 or self.Sxx < 1e-9:
            return None
        return self.Sxy / self.Sxx

    # -------------------------------------------------------------- bookkeep
    def _track_fills(self, obs):
        step = int(obs["step"])
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        if self.last_cash is None:
            self.last_cash = cash
            self.flat_cash = cash
        dpos = pos - self.last_pos
        dcash = cash - self.last_cash

        if pos == 0:
            if self.last_pos != 0:
                pnl = cash - (self.flat_cash if self.flat_cash is not None else cash)
                if pnl < 0:
                    self.edge_mult = min(2.5, self.edge_mult * 1.12)
                    self.cooldown_until = step + 3
                else:
                    self.edge_mult = max(0.7, self.edge_mult * 0.97)
            self.flat_cash = cash
            self.entry_step = -1
        elif dpos != 0:
            px = -dcash / dpos
            if self.last_pos == 0 or (self.last_pos > 0) != (pos > 0):
                self.entry_step = step
                self.entry_px = px
            elif abs(pos) > abs(self.last_pos):
                w_old = abs(self.last_pos)
                w_new = abs(dpos)
                self.entry_px = (self.entry_px * w_old + px * w_new) / (w_old + w_new)

        self.last_pos = pos
        self.last_cash = cash
        return step, pos

    # ------------------------------------------------------------------ main
    def on_tick(self, obs: dict) -> list:
        try:
            step, pos = self._track_fills(obs)
            if not obs.get("bids") or not obs.get("asks"):
                return self._flatten_market(pos) if pos != 0 else []

            score, bb, ba, bq, aq, ask_thin, bid_thin = self._features(obs)
            mid = float(obs.get("mid", (bb + ba) / 2.0))
            spread = ba - bb
            self._calibrate(step, score, mid)
            self._push(self.score_hist, score, 300)

            # --------------------------------------------- holding: get out
            if pos != 0:
                sgn = 1 if pos > 0 else -1
                held = step - self.entry_step if self.entry_step >= 0 else self.max_hold
                pnl_ticks = sgn * (mid - self.entry_px) / self.tick

                if (sgn * score < -self.flip_th or pnl_ticks <= -self.stop_ticks
                        or held >= self.max_hold):
                    return self._flatten_market(pos)

                if pnl_ticks >= 1.0 and sgn * score < 0.1:
                    # Edge realized, pressure faded: cross at the touch
                    if sgn > 0:
                        return self._chunks("sell", pos, "limit", bb)
                    return self._chunks("buy", -pos, "limit", ba)

                if sgn * score > 0.3:
                    return []  # pressure still behind us, let it run a beat

                # Rest an exit at our favorable touch
                if sgn > 0:
                    return self._chunks("sell", pos, "limit", ba)
                return self._chunks("buy", -pos, "limit", bb)

            # --------------------------------------------- flat: hunt vacuums
            if step < self.cooldown_until:
                return []
            if spread > 2.0 * self.tick + 1e-9 or spread <= 0:
                return []

            direction = 0
            if score > 0 and ask_thin:
                direction = 1
            elif score < 0 and bid_thin:
                direction = -1
            if direction == 0:
                return []

            cost = 0.5 * spread * self.edge_mult
            beta = self._beta()
            if beta is not None and beta > 0:
                predicted = beta * abs(score)
                if predicted < cost:
                    return []
                strength = min(1.0, predicted / (3.0 * cost)) if cost > 0 else 1.0
            else:
                sd = float(np.std(self.score_hist)) if len(self.score_hist) > 30 else 0.25
                if abs(score) < max(0.4, 2.0 * sd) * self.edge_mult:
                    return []
                strength = min(1.0, abs(score))

            # Size to what sits on the thin touch: never walk the book
            touch_avail = int(aq if direction > 0 else bq)
            qty = int(max(1, round(self.trade_cap * strength)))
            qty = min(qty, touch_avail, self.max_pos)
            if qty <= 0:
                return []

            if direction > 0:
                return self._chunks("buy", qty, "limit", ba)
            return self._chunks("sell", qty, "limit", bb)

        except Exception:
            try:
                p = int(obs.get("position", 0))
                return self._flatten_market(p) if p != 0 else []
            except Exception:
                return []
