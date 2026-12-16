import math
import numpy as np


class Strategy:
    """
    Screen trader, 1999. Left the pit for a point-and-click terminal.
    Watch the queue, not the chart.
    Join the side where size keeps refreshing at the best price.
    Step away the moment that queue disappears.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # moderate appetite: never use the full book of risk
        self.base_target = max(1, int(0.3 * self.max_pos))
        self.full_target = max(1, int(0.6 * self.max_pos))

        # queue memory
        self.pbb = None
        self.pba = None
        self.pbq = 0.0
        self.paq = 0.0
        self.bid_score = 0.0
        self.ask_score = 0.0
        self.bid_depth_ema = None
        self.ask_depth_ema = None
        self.prev_trades = []

        # position bookkeeping
        self.prev_pos = 0
        self.prev_cash = None
        self.entry = None
        self.hold = 0

        # daily loss limit
        self.start_equity = None
        self.loss_limit = None
        self.dead = False

        # knobs
        self.warmup = 5
        self.enter_th = 0.35
        self.exit_th = -0.15
        self.stop_ticks = 4
        self.max_hold = 120
        self.vanish_frac = 0.35

    # ---------- helpers ----------
    def new_trades(self, cur):
        prev = self.prev_trades
        if not prev:
            return []
        n = len(cur)
        for k in range(len(prev) + 1):
            tail = prev[k:]
            m = len(tail)
            if m <= n and cur[:m] == tail:
                return cur[m:]
        return cur

    def split(self, side, qty, otype="market", price=None, budget=None):
        out = []
        if budget is None:
            budget = self.max_orders
        qty = int(qty)
        while qty > 0 and len(out) < budget:
            q = min(qty, self.max_qty)
            o = {"side": side, "type": otype, "qty": int(q)}
            if otype == "limit":
                o["price"] = round(float(price), 2)
            out.append(o)
            qty -= q
        return out

    def flatten(self, pos):
        if pos > 0:
            return self.split("sell", pos)
        if pos < 0:
            return self.split("buy", -pos)
        return []

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self.run(obs)
        except Exception:
            return []

    def run(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        mid = float(obs.get("mid", 0.0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        tp = list(obs.get("trade_prices") or [])
        tv = list(obs.get("trade_volumes") or [])
        cur_trades = list(zip(tp, tv))
        eps = self.tick * 0.5

        # ---- equity and loss limit ----
        if self.start_equity is None and mid > 0:
            self.start_equity = cash + pos * mid
            self.loss_limit = max(20 * self.tick * self.max_pos, 0.02 * mid * self.max_pos)
        if mid > 0 and self.start_equity is not None:
            pnl = cash + pos * mid - self.start_equity
            if pnl < -self.loss_limit:
                self.dead = True
        if self.dead:
            self.prev_trades = cur_trades
            self.prev_pos = pos
            self.prev_cash = cash
            return self.flatten(pos)

        # ---- entry price tracking from fills ----
        if self.prev_cash is not None:
            dpos = pos - self.prev_pos
            dcash = cash - self.prev_cash
            if dpos != 0:
                fill_px = -dcash / dpos if dpos != 0 else mid
                if fill_px <= 0 or not math.isfinite(fill_px):
                    fill_px = mid
                if self.prev_pos == 0 or (self.prev_pos > 0) != (pos > 0) or pos == 0:
                    self.entry = fill_px if pos != 0 else None
                    self.hold = 0
                elif abs(pos) > abs(self.prev_pos):
                    self.entry = (self.entry * abs(self.prev_pos) + fill_px * abs(dpos)) / abs(pos)
        if pos != 0:
            self.hold += 1
        else:
            self.hold = 0
            self.entry = None
        self.prev_pos = pos
        self.prev_cash = cash

        if not bids or not asks:
            self.prev_trades = cur_trades
            return self.flatten(pos) if pos != 0 else []

        bb, bq = float(bids[0][0]), float(bids[0][1])
        ba, aq = float(asks[0][0]), float(asks[0][1])
        fresh = self.new_trades(cur_trades)
        self.prev_trades = cur_trades

        if self.bid_depth_ema is None:
            self.bid_depth_ema = max(bq, 1.0)
            self.ask_depth_ema = max(aq, 1.0)

        # ---- read the bid queue ----
        bid_vanish = False
        if self.pbb is not None:
            if abs(bb - self.pbb) < eps:
                hit = sum(-v for p, v in fresh if v < 0 and p <= bb + eps)
                expected = max(self.pbq - hit, 0.0)
                refill = (bq - expected) / max(self.bid_depth_ema, 1.0)
                ev = float(np.clip(refill, -2.0, 2.0))
                if hit > 0 and bq >= 0.8 * self.pbq:
                    ev += 0.5  # sellers hit it, size came right back
                self.bid_score = 0.8 * self.bid_score + 0.2 * ev
            elif bb > self.pbb:
                self.bid_score = 0.8 * self.bid_score + 0.2 * 1.0
            else:
                bid_vanish = True
                self.bid_score = min(self.bid_score, 0.0) - 0.3
        if bq < self.vanish_frac * self.bid_depth_ema:
            bid_vanish = True

        # ---- read the ask queue ----
        ask_vanish = False
        if self.pba is not None:
            if abs(ba - self.pba) < eps:
                lift = sum(v for p, v in fresh if v > 0 and p >= ba - eps)
                expected = max(self.paq - lift, 0.0)
                refill = (aq - expected) / max(self.ask_depth_ema, 1.0)
                ev = float(np.clip(refill, -2.0, 2.0))
                if lift > 0 and aq >= 0.8 * self.paq:
                    ev += 0.5
                self.ask_score = 0.8 * self.ask_score + 0.2 * ev
            elif ba < self.pba:
                self.ask_score = 0.8 * self.ask_score + 0.2 * 1.0
            else:
                ask_vanish = True
                self.ask_score = min(self.ask_score, 0.0) - 0.3
        if aq < self.vanish_frac * self.ask_depth_ema:
            ask_vanish = True

        self.bid_score = float(np.clip(self.bid_score, -3.0, 3.0))
        self.ask_score = float(np.clip(self.ask_score, -3.0, 3.0))
        self.bid_depth_ema = 0.9 * self.bid_depth_ema + 0.1 * max(bq, 1.0)
        self.ask_depth_ema = 0.9 * self.ask_depth_ema + 0.1 * max(aq, 1.0)
        self.pbb, self.pba, self.pbq, self.paq = bb, ba, bq, aq

        if step < self.warmup:
            return []

        imb = (bq - aq) / max(bq + aq, 1.0)
        signal = (self.bid_score - self.ask_score) + 0.5 * imb

        orders = []
        budget = self.max_orders

        # ---- manage a long ----
        if pos > 0:
            stop = self.entry is not None and mid <= self.entry - self.stop_ticks * self.tick
            if bid_vanish or signal < self.exit_th or stop or self.hold > self.max_hold:
                return self.flatten(pos)
            if self.entry is not None and ba >= self.entry + self.tick:
                sell_q = pos if signal < self.enter_th else max(1, pos // 2)
                o = self.split("sell", sell_q, "limit", ba, budget // 2)
                orders += o
                budget -= len(o)

        # ---- manage a short ----
        elif pos < 0:
            stop = self.entry is not None and mid >= self.entry + self.stop_ticks * self.tick
            if ask_vanish or signal > -self.exit_th or stop or self.hold > self.max_hold:
                return self.flatten(pos)
            if self.entry is not None and bb <= self.entry - self.tick:
                buy_q = -pos if signal > -self.enter_th else max(1, (-pos) // 2)
                o = self.split("buy", buy_q, "limit", bb, budget // 2)
                orders += o
                budget -= len(o)

        # ---- join the refreshing side ----
        strength = min(1.0, max(0.0, (abs(signal) - self.enter_th) / self.enter_th))
        target = int(self.base_target + (self.full_target - self.base_target) * strength)

        if signal > self.enter_th and not bid_vanish and pos >= 0 and budget > 0:
            want = target - pos
            if want > 0:
                orders += self.split("buy", want, "limit", bb, budget)
        elif signal < -self.enter_th and not ask_vanish and pos <= 0 and budget > 0:
            want = target + pos
            if want > 0:
                orders += self.split("sell", want, "limit", ba, budget)

        return orders
