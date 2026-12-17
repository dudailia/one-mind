# Strategy: Defended-level resilience trader that tracks how long each best-bid/best-ask price has survived and how much opposing print volume and queue refills it absorbed, leans toward the side with the stronger defended touch, rides the break once a long-defended level gives way, removes the part explained by recent trend via a rolling RLS fit, and steps toward the target with passive touch quotes plus market orders for large gaps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_tp = []
        self.prev_tv = []

        # bid level state
        self.bid_px = None
        self.bid_age = 0
        self.bid_abs = 0.0
        self.bid_ref = 0
        self.bid_qty = 0.0
        # ask level state
        self.ask_px = None
        self.ask_age = 0
        self.ask_abs = 0.0
        self.ask_ref = 0
        self.ask_qty = 0.0

        self.impulse = 0.0
        self.stepvol = 5.0
        self.diff_scale = 0.5
        self.lvl_scale = 0.5

        self.mids = []
        self.ema_f = None
        self.ema_s = None
        self.vol = None

        self.w = np.zeros(3)
        self.P = np.eye(3) * 10.0
        self.lam = 0.995

        self.last_pos = 0
        self.idle = 0

    # ---------- helpers ----------
    def _new_prints(self, tp, tv):
        ptp, ptv = self.prev_tp, self.prev_tv
        n = len(tp)
        if n == 0:
            return [], []
        if not ptp:
            return [], []
        m = len(ptp)
        for k in range(0, n + 1):
            keep = n - k
            if keep > m:
                continue
            if keep == 0:
                return tp, tv
            if tp[:keep] == ptp[m - keep:] and tv[:keep] == ptv[m - keep:]:
                return tp[keep:], tv[keep:]
        return tp, tv

    def _strength(self, age, absorbed, ref):
        a = min(age, 60)
        return math.sqrt(a) * (absorbed / (self.stepvol + 1.0)) * (1.0 + 0.25 * min(ref, 8))

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))
        tp = list(obs.get("trade_prices") or [])
        tv = list(obs.get("trade_volumes") or [])
        if not bids or not asks:
            self.prev_tp, self.prev_tv = tp, tv
            return []
        bb, bq = float(bids[0][0]), float(bids[0][1])
        ba, aq = float(asks[0][0]), float(asks[0][1])
        mid = float(obs.get("mid", 0.5 * (bb + ba)))
        if not (mid > 0) or math.isnan(mid):
            mid = 0.5 * (bb + ba)
        half = 0.5 * self.tick

        # activity tracking
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # new prints, attributed to the levels that stood before this step
        npx, nvol = self._new_prints(tp, tv)
        self.prev_tp, self.prev_tv = tp, tv
        tot = 0.0
        sell_hit = 0.0
        buy_hit = 0.0
        for p, v in zip(npx, nvol):
            tot += abs(v)
            if v < 0 and self.bid_px is not None and p <= self.bid_px + half:
                sell_hit += -v
            elif v > 0 and self.ask_px is not None and p >= self.ask_px - half:
                buy_hit += v
        self.stepvol = 0.97 * self.stepvol + 0.03 * tot
        self.bid_abs += sell_hit
        self.ask_abs += buy_hit

        # bid level update
        if self.bid_px is None:
            self.bid_px, self.bid_age, self.bid_abs, self.bid_ref, self.bid_qty = bb, 1, 0.0, 0, bq
        elif abs(bb - self.bid_px) < half:
            self.bid_age += 1
            if bq > self.bid_qty and sell_hit > 0:
                self.bid_ref += 1
            self.bid_qty = bq
        else:
            if bb < self.bid_px and self.bid_age >= 5:
                s = self._strength(self.bid_age, self.bid_abs, self.bid_ref)
                self.impulse -= min(2.5, s / max(self.lvl_scale, 0.05))
            self.bid_px, self.bid_age, self.bid_abs, self.bid_ref, self.bid_qty = bb, 1, 0.0, 0, bq

        # ask level update
        if self.ask_px is None:
            self.ask_px, self.ask_age, self.ask_abs, self.ask_ref, self.ask_qty = ba, 1, 0.0, 0, aq
        elif abs(ba - self.ask_px) < half:
            self.ask_age += 1
            if aq > self.ask_qty and buy_hit > 0:
                self.ask_ref += 1
            self.ask_qty = aq
        else:
            if ba > self.ask_px and self.ask_age >= 5:
                s = self._strength(self.ask_age, self.ask_abs, self.ask_ref)
                self.impulse += min(2.5, s / max(self.lvl_scale, 0.05))
            self.ask_px, self.ask_age, self.ask_abs, self.ask_ref, self.ask_qty = ba, 1, 0.0, 0, aq

        self.impulse *= 0.85

        sb = self._strength(self.bid_age, self.bid_abs, self.bid_ref)
        sa = self._strength(self.ask_age, self.ask_abs, self.ask_ref)
        d = sb - sa
        self.diff_scale = 0.98 * self.diff_scale + 0.02 * abs(d)
        self.lvl_scale = 0.98 * self.lvl_scale + 0.02 * 0.5 * (sb + sa)
        raw = 0.6 * math.tanh(d / max(self.diff_scale, 0.1)) + 0.6 * math.tanh(self.impulse)

        # trend features
        prev_mid = self.mids[-1] if self.mids else mid
        self.mids.append(mid)
        if len(self.mids) > 30:
            self.mids.pop(0)
        dm = mid - prev_mid
        if self.vol is None:
            self.vol = max(self.tick, abs(dm))
            self.ema_f = mid
            self.ema_s = mid
        self.vol = 0.97 * self.vol + 0.03 * abs(dm)
        self.ema_f += 0.2 * (mid - self.ema_f)
        self.ema_s += 0.03 * (mid - self.ema_s)
        v = max(self.vol, self.tick * 0.5)
        r5 = (mid - self.mids[-6]) / (v * math.sqrt(5)) if len(self.mids) >= 6 else 0.0
        es = (self.ema_f - self.ema_s) / (v * 3.0)
        x = np.array([1.0, max(-5.0, min(5.0, r5)), max(-5.0, min(5.0, es))])

        yhat = float(self.w @ x)
        resid = raw - yhat
        Px = self.P @ x
        g = Px / (self.lam + float(x @ Px))
        self.w = self.w + g * resid
        self.P = (self.P - np.outer(g, Px)) / self.lam
        if not np.all(np.isfinite(self.P)) or np.trace(self.P) > 1e6:
            self.P = np.eye(3) * 10.0
            self.w = np.zeros(3)

        sig = max(-1.0, min(1.0, 1.6 * resid))
        target = int(round(sig * 0.9 * self.max_pos))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        orders = []
        if abs(diff) >= 4:
            q = min(abs(diff), self.max_qty)
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": q})
            rem = abs(diff) - q
            if rem > 0:
                q2 = min(rem, self.max_qty)
                if diff > 0:
                    orders.append({"side": "buy", "type": "limit", "price": round(bb, 2), "qty": q2})
                else:
                    orders.append({"side": "sell", "type": "limit", "price": round(ba, 2), "qty": q2})
        elif diff != 0:
            if self.idle >= 2:
                orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": abs(diff)})
            elif diff > 0:
                orders.append({"side": "buy", "type": "limit", "price": round(bb, 2), "qty": abs(diff)})
            else:
                orders.append({"side": "sell", "type": "limit", "price": round(ba, 2), "qty": abs(diff)})
        else:
            # on target: keep small two-sided presence, lean with signal
            if self.idle >= 3:
                side = "buy" if (sig > 0 or (sig == 0 and pos < 0)) else "sell"
                orders.append({"side": side, "type": "market", "qty": 1})
            else:
                if pos < self.max_pos:
                    orders.append({"side": "buy", "type": "limit", "price": round(bb, 2), "qty": 1})
                if pos > -self.max_pos:
                    orders.append({"side": "sell", "type": "limit", "price": round(ba, 2), "qty": 1})

        return orders[: self.max_orders]
