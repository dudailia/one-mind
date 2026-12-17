# Strategy: Probe-markout toxicity trader that rests tiny 1-share probe quotes at the touch only to sample counterparties, measures each probe fill's drift-adjusted 10-step markout per side, forms a buy-side vs sell-side adverse-selection asymmetry, strips trend/return exposure by online RLS, smooths it into a slow (~12-step) directional target and moves toward that target with market orders, never skewing quotes by inventory.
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
        self.mids = []
        self.pending = []  # (step, side, price)
        self.mk_b = 0.0
        self.mk_s = 0.0
        self.n_b = 0.0
        self.n_s = 0.0
        self.vol = None
        self.drift = 0.0
        self.ema_f = None
        self.ema_s = None
        self.P = np.eye(3) * 100.0
        self.w = np.zeros(3)
        self.lam = 0.995
        self.res_var = 1e-4
        self.zs = 0.0
        self.last_change = 0
        self.sent_mkt = 0
        self.probe_bid = None
        self.probe_ask = None

    def _rnd(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0))
        pos = int(obs.get("position", 0))
        bb = float(obs.get("best_bid", mid - self.tick))
        ba = float(obs.get("best_ask", mid + self.tick))
        if not (mid > 0) or not math.isfinite(mid):
            self.prev_pos = pos
            self.sent_mkt = 0
            self.probe_bid = self.probe_ask = None
            return []
        if not (ba > bb) or not math.isfinite(bb) or not math.isfinite(ba):
            bb, ba = mid - self.tick, mid + self.tick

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

        # --- detect probe fills (position change not explained by our market order) ---
        if self.prev_pos is not None:
            dpos = pos - self.prev_pos
            if dpos != 0:
                self.last_change = step
            pd = dpos - self.sent_mkt
            if pd == 1 and self.probe_bid is not None:
                self.pending.append((step, 1, self.probe_bid))
            elif pd == -1 and self.probe_ask is not None:
                self.pending.append((step, -1, self.probe_ask))
            if len(self.pending) > 200:
                self.pending = self.pending[-200:]
        self.prev_pos = pos

        # --- mature markouts ---
        keep = []
        for (s0, side, px) in self.pending:
            if step - s0 >= self.H:
                adj = mid - px - self.drift * (step - s0)
                m = side * adj / (vol * math.sqrt(self.H))
                m = max(-5.0, min(5.0, m))
                if side > 0:
                    self.mk_b = 0.85 * self.mk_b + 0.15 * m
                    self.n_b += 1
                else:
                    self.mk_s = 0.85 * self.mk_s + 0.15 * m
                    self.n_s += 1
            else:
                keep.append((s0, side, px))
        self.pending = keep

        # bad buy-fill markouts => informed sellers (bearish); bad sell-fill markouts => informed buyers (bullish)
        conf = min(1.0, min(self.n_b, self.n_s) / 6.0)
        raw = conf * (self.mk_b - self.mk_s)

        # --- strip trend / return exposure by RLS ---
        trend = (self.ema_f - self.ema_s) / (vol * 4.0)
        r8 = (mid - self.mids[-9]) / (vol * 3.0) if len(self.mids) >= 9 else 0.0
        x = np.array([1.0, max(-5.0, min(5.0, trend)), max(-5.0, min(5.0, r8))])
        pred = float(self.w @ x)
        resid = raw - pred
        Px = self.P @ x
        k = Px / (self.lam + float(x @ Px))
        self.w = self.w + k * resid
        self.P = (self.P - np.outer(k, Px)) / self.lam
        if not np.all(np.isfinite(self.P)) or np.trace(self.P) > 1e6 or not np.all(np.isfinite(self.w)):
            self.P = np.eye(3) * 100.0
            self.w = np.zeros(3)
        self.res_var = 0.98 * self.res_var + 0.02 * resid * resid
        z = resid / math.sqrt(self.res_var + 1e-8)
        z = max(-4.0, min(4.0, z))
        self.zs = 0.92 * self.zs + 0.08 * z

        target = int(round(0.8 * self.max_pos * math.tanh(0.8 * self.zs) * (0.3 + 0.7 * conf)))
        target = max(-self.max_pos, min(self.max_pos, target))
        gap = target - pos

        orders = []
        # --- tiny symmetric probes at the touch (sampling only, no inventory skew) ---
        self.probe_bid = self.probe_ask = None
        if pos < self.max_pos - 1:
            self.probe_bid = self._rnd(bb)
            orders.append({"side": "buy", "type": "limit", "price": self.probe_bid, "qty": 1})
        if pos > -self.max_pos + 1:
            self.probe_ask = self._rnd(ba)
            orders.append({"side": "sell", "type": "limit", "price": self.probe_ask, "qty": 1})

        # --- directional moves toward smoothed target ---
        idle = step - self.last_change
        mq = 0
        mside = None
        if abs(gap) >= 2:
            mq = min(self.max_qty, max(1, abs(gap) // 2))
            mside = "buy" if gap > 0 else "sell"
        elif idle >= 2:
            d = gap if gap != 0 else (1 if self.zs >= 0 else -1)
            if d > 0 and pos >= self.max_pos - 1:
                d = -1
            elif d < 0 and pos <= -self.max_pos + 1:
                d = 1
            mside = "buy" if d > 0 else "sell"
            mq = 1
        self.sent_mkt = 0
        if mside is not None and mq > 0:
            if mside == "buy":
                mq = min(mq, self.max_pos - pos - (1 if self.probe_bid is not None else 0))
            else:
                mq = min(mq, self.max_pos + pos - (1 if self.probe_ask is not None else 0))
            if mq > 0:
                orders.append({"side": mside, "type": "market", "qty": int(mq)})
                self.sent_mkt = int(mq) if mside == "buy" else -int(mq)

        return orders[: self.max_orders]
