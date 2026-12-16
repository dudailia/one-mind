import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # market state
        self.mids = []
        self.var_t = 1.0
        self.spread_ema = None

        # fill / markout tracking (adverse selection control)
        self.prev_pos = 0
        self.prev_cash = None
        self.pending = []
        self.mark_h = 10
        self.edge = 0.0
        self.n_marks = 0

        # online ridge regression of H-step forward mid change on features
        self.nf = 5
        self.H = 5
        self.lam = 0.998
        self.ridge = 5.0
        self.A = np.zeros((self.nf, self.nf))
        self.b = np.zeros(self.nf)
        self.w = np.zeros(self.nf)
        self.hist = []
        self.n_obs = 0
        self.err_m = 0.0
        self.err_b = 1e-9
        self.n_eval = 0
        self.warmup = 300

    # ------------------------------------------------------------------ utils
    @staticmethod
    def _clip(x, lo, hi):
        return lo if x < lo else (hi if x > hi else x)

    @staticmethod
    def _qsum(levels, n):
        s = 0.0
        for lv in levels[:n]:
            try:
                q = float(lv[1])
                if q > 0 and math.isfinite(q):
                    s += q
            except Exception:
                pass
        return s

    def _px(self, t):
        return round(t * self.tick, 8)

    # --------------------------------------------------------------- main API
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        step = int(obs.get("step", 0))
        bids = list(obs.get("bids") or [])
        asks = list(obs.get("asks") or [])
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))

        if bb is None or ba is None:
            self.prev_pos, self.prev_cash = pos, cash
            return []
        bb = float(bb)
        ba = float(ba)
        if not (math.isfinite(bb) and math.isfinite(ba)) or bb <= 0 or ba <= bb:
            self.prev_pos, self.prev_cash = pos, cash
            return []

        bbt = int(round(bb / tick))
        bat = int(round(ba / tick))
        if bat <= bbt:
            self.prev_pos, self.prev_cash = pos, cash
            return []
        mid_t = 0.5 * (bbt + bat)
        spread_t = bat - bbt

        # ------------------------------------------------------ volatility
        if self.mids:
            d = mid_t - self.mids[-1]
            self.var_t = 0.98 * self.var_t + 0.02 * min(d * d, 400.0)
        sig_t = math.sqrt(max(self.var_t, 1e-6))
        if self.spread_ema is None:
            self.spread_ema = float(spread_t)
        else:
            self.spread_ema = 0.97 * self.spread_ema + 0.03 * min(spread_t, 50)

        # ------------------------------------------------------ features
        bq = self._qsum(bids, 3)
        aq = self._qsum(asks, 3)
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        q1b = self._qsum(bids, 1) if bids else 1.0
        q1a = self._qsum(asks, 1) if asks else 1.0
        if q1a + q1b > 0:
            micro_t = (bbt * q1a + bat * q1b) / (q1a + q1b)
        else:
            micro_t = mid_t
        micro_off = micro_t - mid_t

        tv = obs.get("trade_volumes") or []
        tv = list(tv)[-20:]
        flow = 0.0
        if tv:
            tot = 0.0
            sgn = 0.0
            for v in tv:
                try:
                    fv = float(v)
                    if math.isfinite(fv):
                        tot += abs(fv)
                        sgn += fv
                except Exception:
                    pass
            if tot > 0:
                flow = sgn / tot

        ret1 = self._clip(mid_t - self.mids[-1], -10.0, 10.0) if self.mids else 0.0
        ret10 = self._clip(mid_t - self.mids[-10], -20.0, 20.0) if len(self.mids) >= 10 else 0.0

        x = np.array([imb, flow, ret1, ret10 / 3.0, micro_off], dtype=float)

        # ------------------------------------------------------ fill inference
        if self.prev_cash is not None:
            dq = pos - self.prev_pos
            if dq != 0:
                dc = cash - self.prev_cash
                px_t = -dc / dq / tick
                ref = self.mids[-1] if self.mids else mid_t
                if math.isfinite(px_t) and abs(px_t - ref) < 20 + 10 * sig_t + spread_t:
                    self.pending.append((step, px_t, 1.0 if dq > 0 else -1.0))
                    if len(self.pending) > 300:
                        self.pending.pop(0)
        while self.pending and step - self.pending[0][0] >= self.mark_h:
            _, p0, s0 = self.pending.pop(0)
            m = self._clip(s0 * (mid_t - p0), -30.0, 30.0)
            self.edge = 0.97 * self.edge + 0.03 * m
            self.n_marks += 1
        extra = self._clip(-0.6 * self.edge, 0.0, 4.0) if self.n_marks >= 30 else 0.0

        # ------------------------------------------------------ model update
        if len(self.hist) >= self.H:
            x0, m0, p0 = self.hist.pop(0)
            y = self._clip(mid_t - m0, -20.0, 20.0)
            self.A = self.lam * self.A + np.outer(x0, x0)
            self.b = self.lam * self.b + x0 * y
            self.n_obs += 1
            if p0 is not None:
                self.err_m = 0.995 * self.err_m + 0.005 * (y - p0) ** 2
                self.err_b = 0.995 * self.err_b + 0.005 * y * y
                self.n_eval += 1
            try:
                w = np.linalg.solve(self.A + self.ridge * np.eye(self.nf), self.b)
                if np.all(np.isfinite(w)):
                    self.w = w
            except Exception:
                pass

        pred = None
        scale = 0.0
        if self.n_obs >= self.warmup:
            pr = float(np.dot(self.w, x))
            if math.isfinite(pr):
                lim = spread_t + 3.0 * sig_t
                pred = self._clip(pr, -lim, lim)
            if self.n_eval >= 100 and self.err_b > 1e-8:
                r2 = 1.0 - self.err_m / self.err_b
                scale = self._clip(r2 / 0.03, 0.0, 1.0)
        self.hist.append((x, mid_t, pred))

        self.mids.append(mid_t)
        if len(self.mids) > 60:
            self.mids.pop(0)

        # ------------------------------------------------------ fair value
        alpha = scale * 0.6 * pred if pred is not None else 0.0
        fair_t = mid_t + (1.0 - scale) * micro_off + alpha

        f = pos / float(self.max_pos) if self.max_pos > 0 else 0.0
        skew_t = f * 2.0 * max(1.0, 2.0 * sig_t)
        res_t = fair_t - skew_t

        h_t = max(0.5, 0.35 * self.spread_ema, 0.6 * sig_t) + extra

        bid_t = int(math.floor(res_t - h_t + 1e-9))
        ask_t = int(math.ceil(res_t + h_t - 1e-9))
        bid_t = min(bid_t, bat - 1)
        ask_t = max(ask_t, bbt + 1)
        if bid_t >= ask_t:
            bid_t = ask_t - 1

        # ------------------------------------------------------ orders
        orders = []
        buy_room = max(0, self.max_pos - pos)
        sell_room = max(0, self.max_pos + pos)
        mq = self.max_qty

        # emergency inventory reduction
        if pos > 0.9 * self.max_pos:
            q = min(mq, pos - int(0.75 * self.max_pos), sell_room)
            if q > 0:
                orders.append({"side": "sell", "type": "limit", "price": self._px(bbt), "qty": int(q)})
                sell_room -= q
        elif pos < -0.9 * self.max_pos:
            q = min(mq, -pos - int(0.75 * self.max_pos), buy_room)
            if q > 0:
                orders.append({"side": "buy", "type": "limit", "price": self._px(bat), "qty": int(q)})
                buy_room -= q

        # alpha-driven taking (only when model is validated)
        if scale > 0.3 and not orders:
            thr = 1.0 + 0.5 * extra
            if res_t - bat > thr and buy_room > 0:
                q = int(min(mq, max(1, q1a), buy_room))
                if q > 0:
                    orders.append({"side": "buy", "type": "limit", "price": self._px(bat), "qty": q})
                    buy_room -= q
            elif bbt - res_t > thr and sell_room > 0:
                q = int(min(mq, max(1, q1b), sell_room))
                if q > 0:
                    orders.append({"side": "sell", "type": "limit", "price": self._px(bbt), "qty": q})
                    sell_room -= q

        # passive layered quotes
        buy_size = int(round(mq * self._clip(1.0 - f, 0.0, 1.0)))
        sell_size = int(round(mq * self._clip(1.0 + f, 0.0, 1.0)))
        L = max(1, int(round(0.7 * sig_t)))
        levels = 3
        slots = self.max_orders - len(orders)

        for i in range(levels):
            if slots <= 0:
                break
            if buy_size > 0 and buy_room > 0 and slots > 0:
                q = min(buy_size, buy_room, mq)
                p = bid_t - i * L
                if q > 0 and p > 0:
                    orders.append({"side": "buy", "type": "limit", "price": self._px(p), "qty": int(q)})
                    buy_room -= q
                    slots -= 1
            if sell_size > 0 and sell_room > 0 and slots > 0:
                q = min(sell_size, sell_room, mq)
                p = ask_t + i * L
                if q > 0:
                    orders.append({"side": "sell", "type": "limit", "price": self._px(p), "qty": int(q)})
                    sell_room -= q
                    slots -= 1

        self.prev_pos = pos
        self.prev_cash = cash
        return orders[: self.max_orders]
