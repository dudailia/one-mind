# Strategy: Self-markout toxicity trader that quotes passively at the touch, detects its own fills from position/cash changes, measures each fill's drift-adjusted 10-step markout, builds a bid-side vs ask-side adverse-selection asymmetry (which side's counterparties are informed), strips trend/return exposure by online RLS, and leans inventory toward the informed side while widening quotes when overall toxicity is high.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.H = 10
        self.prev_pos = None
        self.prev_cash = None
        self.mids = []
        self.pending = []  # (step, side, price, qty)
        self.mk_b = 0.0
        self.mk_s = 0.0
        self.n_b = 0.0
        self.n_s = 0.0
        self.tox = 0.0
        self.vol = None
        self.drift = 0.0
        self.ema_f = None
        self.ema_s = None
        self.P = np.eye(3) * 100.0
        self.w = np.zeros(3)
        self.lam = 0.995
        self.res_var = 1e-4
        self.last_change = 0
        self.flip = 1

    def _rnd(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0))
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        bb = float(obs.get("best_bid", mid - self.tick))
        ba = float(obs.get("best_ask", mid + self.tick))
        spread = float(obs.get("spread", ba - bb))
        if not (mid > 0) or not math.isfinite(mid):
            self.prev_pos, self.prev_cash = pos, cash
            return []
        if not (ba > bb):
            bb, ba = mid - self.tick, mid + self.tick
            spread = ba - bb

        # --- market state ---
        if self.mids:
            dm = mid - self.mids[-1]
            a = abs(dm)
            self.vol = a if self.vol is None else 0.97 * self.vol + 0.03 * a
            self.drift = 0.99 * self.drift + 0.01 * dm
        self.mids.append(mid)
        if len(self.mids) > 64:
            self.mids = self.mids[-64:]
        vol = max(self.vol if self.vol is not None else self.tick, 0.5 * self.tick)
        self.ema_f = mid if self.ema_f is None else self.ema_f + 0.15 * (mid - self.ema_f)
        self.ema_s = mid if self.ema_s is None else self.ema_s + 0.03 * (mid - self.ema_s)

        # --- detect own fills ---
        if self.prev_pos is not None:
            dpos = pos - self.prev_pos
            if dpos != 0:
                self.last_change = step
                dcash = cash - self.prev_cash
                px = -dcash / dpos
                if not math.isfinite(px) or abs(px - mid) > 0.05 * mid:
                    px = mid
                self.pending.append((step, 1 if dpos > 0 else -1, px, abs(dpos)))
                if len(self.pending) > 200:
                    self.pending = self.pending[-200:]
        self.prev_pos, self.prev_cash = pos, cash

        # --- mature markouts ---
        keep = []
        for (s0, side, px, q) in self.pending:
            if step - s0 >= self.H:
                adj = mid - px - self.drift * (step - s0)
                m = side * adj / (vol * math.sqrt(self.H))
                m = max(-5.0, min(5.0, m))
                a = min(0.25, 0.04 * math.sqrt(q))
                if side > 0:
                    self.mk_b = (1 - a) * self.mk_b + a * m
                    self.n_b += 1
                else:
                    self.mk_s = (1 - a) * self.mk_s + a * m
                    self.n_s += 1
                self.tox = 0.95 * self.tox + 0.05 * (-m)
            else:
                keep.append((s0, side, px, q))
        self.pending = keep

        # bullish when sellers-to-us (our ask fills) are the toxic side
        conf = min(1.0, min(self.n_b, self.n_s) / 8.0)
        raw = conf * (self.mk_b - self.mk_s)

        # --- strip trend / return exposure by RLS ---
        trend = (self.ema_f - self.ema_s) / (vol * 4.0)
        r8 = (mid - self.mids[-9]) / (vol * 3.0) if len(self.mids) >= 9 else 0.0
        x = np.array([1.0, max(-5, min(5, trend)), max(-5, min(5, r8))])
        pred = float(self.w @ x)
        resid = raw - pred
        Px = self.P @ x
        k = Px / (self.lam + float(x @ Px))
        self.w = self.w + k * resid
        self.P = (self.P - np.outer(k, Px)) / self.lam
        if not np.all(np.isfinite(self.P)) or np.trace(self.P) > 1e6:
            self.P = np.eye(3) * 100.0
            self.w = np.zeros(3)
        self.res_var = 0.98 * self.res_var + 0.02 * resid * resid
        z = resid / math.sqrt(self.res_var + 1e-8)
        z = max(-4.0, min(4.0, z))

        target = int(round(0.6 * self.max_pos * math.tanh(0.6 * z) * (0.3 + 0.7 * conf)))
        target = max(-self.max_pos, min(self.max_pos, target))
        gap = target - pos

        orders = []
        # --- passive quoting around inventory/target-skewed fair ---
        tox_w = max(0.0, min(2.0, self.tox))
        hw = max(spread / 2.0, self.tick) * (1.0 + 0.5 * tox_w)
        skew = 0.04 * gap * self.tick * max(1.0, spread / self.tick)
        fair = mid + skew
        bid_px = self._rnd(min(bb, fair - hw))
        ask_px = self._rnd(max(ba, fair + hw))
        if ask_px <= bid_px:
            ask_px = self._rnd(bid_px + self.tick)
        base = max(1, int(round(self.max_qty * (0.5 - 0.15 * tox_w))))
        bq = int(max(0, min(self.max_qty, base + gap / 6.0)))
        aq = int(max(0, min(self.max_qty, base - gap / 6.0)))
        bq = min(bq, self.max_pos - pos)
        aq = min(aq, self.max_pos + pos)
        if bq > 0:
            orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": int(bq)})
        if aq > 0:
            orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": int(aq)})

        # --- aggressive moves toward target / keep active ---
        idle = step - self.last_change
        mq = 0
        mside = None
        if abs(gap) >= 15:
            mq = min(self.max_qty, max(2, abs(gap) // 3))
            mside = "buy" if gap > 0 else "sell"
        elif idle >= 3:
            if gap != 0:
                mq = min(self.max_qty, max(1, abs(gap)))
                mside = "buy" if gap > 0 else "sell"
            else:
                self.flip = -self.flip
                if pos >= self.max_pos - 2:
                    mside = "sell"
                elif pos <= -self.max_pos + 2:
                    mside = "buy"
                else:
                    mside = "buy" if self.flip > 0 else "sell"
                mq = 2
        if mside is not None and mq > 0:
            if mside == "buy":
                mq = min(mq, self.max_pos - pos)
            else:
                mq = min(mq, self.max_pos + pos)
            if mq > 0:
                orders.append({"side": mside, "type": "market", "qty": int(mq)})

        return orders[: self.max_orders]
