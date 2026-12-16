# Strategy: Short-horizon signal trader that combines order-book imbalance, recent signed trade flow, microprice tilt and short-term mean reversion into a z-scored signal, enters on threshold crossings and exits within about 1-10 steps via profit-take, stop, signal-reversal or time limits, while adapting its threshold to stay active.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.last_mid = None
        self.ema_fast = None
        self.ema_slow = None
        self.var_dm = 0.0
        self.sig_mean = 0.0
        self.sig_var = 1e-4
        self.n = 0

        self.last_pos = 0
        self.entry_step = 0
        self.entry_price = 0.0
        self.change_hist = []
        self.th = 0.9
        self.max_hold = 10

    # ---------- helpers ----------
    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _orders(self, side, qty, otype, price=None):
        out = []
        qty = int(abs(qty))
        while qty > 0 and len(out) < self.max_orders:
            q = min(qty, self.max_qty)
            o = {"side": side, "type": otype, "qty": int(q)}
            if otype == "limit":
                o["price"] = float(price)
            out.append(o)
            qty -= q
        return out

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._step(obs)
        except Exception:
            return []

    def _step(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")

        if bb is None or ba is None or mid is None:
            return []
        bb = float(bb); ba = float(ba); mid = float(mid)
        if not (math.isfinite(bb) and math.isfinite(ba) and math.isfinite(mid)) or ba <= bb:
            return []
        spread = ba - bb

        # ---- position bookkeeping ----
        changed = pos != self.last_pos
        self.change_hist.append(1 if changed else 0)
        if len(self.change_hist) > 30:
            self.change_hist.pop(0)
        if changed:
            if self.last_pos == 0 or (pos != 0 and np.sign(pos) != np.sign(self.last_pos)):
                self.entry_step = step
                self.entry_price = mid
            elif abs(pos) > abs(self.last_pos):
                add = abs(pos) - abs(self.last_pos)
                self.entry_price = (self.entry_price * abs(self.last_pos) + mid * add) / abs(pos)
        self.last_pos = pos

        # ---- volatility / EMAs ----
        if self.last_mid is None:
            self.last_mid = mid
            self.ema_fast = mid
            self.ema_slow = mid
        dm = mid - self.last_mid
        self.last_mid = mid
        self.var_dm = 0.95 * self.var_dm + 0.05 * dm * dm if self.n > 0 else max(dm * dm, self.tick ** 2)
        sigma = max(math.sqrt(self.var_dm), self.tick * 0.5)
        self.ema_fast += 0.4 * (mid - self.ema_fast)
        self.ema_slow += 0.05 * (mid - self.ema_slow)
        self.n += 1

        # ---- signal components ----
        bq = 0.0; aq = 0.0
        for i, lvl in enumerate(bids[:5]):
            bq += float(lvl[1]) / (i + 1.0)
        for i, lvl in enumerate(asks[:5]):
            aq += float(lvl[1]) / (i + 1.0)
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        b1 = float(bids[0][1]) if bids else 0.0
        a1 = float(asks[0][1]) if asks else 0.0
        if b1 + a1 > 0:
            micro = (ba * b1 + bb * a1) / (b1 + a1)
            micro_tilt = (micro - mid) / max(spread, self.tick)
        else:
            micro_tilt = 0.0

        tv = obs.get("trade_volumes") or []
        recent = [float(v) for v in tv[-12:]]
        if recent:
            w = np.linspace(0.4, 1.0, len(recent))
            sv = np.array(recent)
            den = float(np.sum(w * np.abs(sv)))
            flow = float(np.sum(w * sv)) / den if den > 0 else 0.0
        else:
            flow = 0.0

        mom = math.tanh((self.ema_fast - self.ema_slow) / (2.0 * sigma))
        rev = -math.tanh((mid - self.ema_slow) / (4.0 * sigma))

        raw = 0.40 * imb + 0.25 * flow + 0.20 * micro_tilt + 0.10 * mom + 0.15 * rev

        # standardize
        self.sig_mean = 0.97 * self.sig_mean + 0.03 * raw
        d = raw - self.sig_mean
        self.sig_var = 0.97 * self.sig_var + 0.03 * d * d
        z = d / math.sqrt(max(self.sig_var, 1e-8))
        if self.n < 15:
            z *= self.n / 15.0

        # ---- adaptive activity control ----
        rate = sum(self.change_hist) / float(len(self.change_hist))
        if len(self.change_hist) >= 10:
            if rate < 0.40:
                self.th = max(0.25, self.th * 0.96)
            elif rate > 0.65:
                self.th = min(2.0, self.th * 1.02)
        th = self.th
        lazy = len(self.change_hist) >= 10 and rate < 0.34

        # ---- decide target ----
        base = 30
        strength = min(abs(z) / max(th, 1e-6), 2.5)
        entry_size = int(min(self.max_pos, base * (0.6 + 0.5 * strength)))
        target = pos
        urgent = False
        passive_exit = False

        if pos == 0:
            if z > th:
                target = entry_size
            elif z < -th:
                target = -entry_size
        else:
            dirn = 1 if pos > 0 else -1
            age = step - self.entry_step
            pnl_ticks = (mid - self.entry_price) * dirn
            stop = max(3.0 * sigma, 2.0 * spread, 3 * self.tick)
            take = max(2.0 * sigma, 1.5 * spread, 2 * self.tick)

            if age >= self.max_hold:
                target = 0; urgent = True
            elif pnl_ticks < -stop:
                target = 0; urgent = True
            elif z * dirn < -th:
                target = -dirn * entry_size if abs(z) > 1.5 * th else 0
                urgent = True
            elif pnl_ticks > take:
                target = 0; passive_exit = True
            elif z * dirn < 0.2 * th and age >= 3:
                target = int(pos / 2); passive_exit = True
            elif age >= 6:
                target = int(pos * 0.5); passive_exit = True
            elif z * dirn > th and abs(pos) < self.max_pos:
                target = dirn * min(self.max_pos, abs(pos) + int(base * 0.5))

        target = int(max(-self.max_pos, min(self.max_pos, target)))
        delta = target - pos
        if delta == 0:
            # mild nudge to avoid stale idling when activity is low
            if lazy and pos != 0:
                delta = -int(np.sign(pos)) * min(abs(pos), 10)
                urgent = True
            elif lazy and pos == 0 and abs(z) > 0.15:
                delta = 10 if z > 0 else -10
                urgent = True
            else:
                return []

        side = "buy" if delta > 0 else "sell"
        aggressive = urgent or lazy or abs(z) > 1.6 * th

        if aggressive and not passive_exit:
            # marketable limit a couple of ticks through the touch
            px = self._rp(ba + 2 * self.tick) if side == "buy" else self._rp(bb - 2 * self.tick)
            return self._orders(side, delta, "limit", px)

        # passive / semi-passive: improve the touch by a tick if spread allows
        if side == "buy":
            px = bb + self.tick if spread > 1.5 * self.tick else bb
            px = min(px, ba - self.tick) if spread > 1.5 * self.tick else px
        else:
            px = ba - self.tick if spread > 1.5 * self.tick else ba
            px = max(px, bb + self.tick) if spread > 1.5 * self.tick else px
        return self._orders(side, delta, "limit", self._rp(px))
