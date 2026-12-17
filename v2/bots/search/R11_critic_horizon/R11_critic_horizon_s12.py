# Strategy: Short-horizon absorption-reversal trader that detects bursts of one-sided aggressive trade flow which fail to move the mid while the passive side's resting queue holds firm, then trades with the absorbing passive side and decays the position out over 2-10 steps with stop, target, time and flip exits.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_p = np.zeros(0)
        self.prev_v = np.zeros(0)
        self.flows = []
        self.mids = []
        self.W = 4

        self.varF = None
        self.varM = None
        self.var1 = None
        self.avg_bid_q = None
        self.avg_ask_q = None

        self.sig_hist = []
        self.thr = 0.4

        self.active = False
        self.dir = 0
        self.size = 0
        self.entry_step = 0
        self.first_entry_step = 0
        self.hold = 5
        self.entry_mid = 0.0
        self.stop_ticks = 3.0
        self.target_ticks = 3.0

    # ---------- helpers ----------
    def _new_flow(self, prices, vols):
        cur_p = np.asarray(prices, dtype=float)
        cur_v = np.asarray(vols, dtype=float)
        L = len(cur_p)
        Lp = len(self.prev_p)
        n_new = L
        if L > 0 and Lp > 0:
            for overlap in range(min(L, Lp), 0, -1):
                if (np.array_equal(cur_p[:overlap], self.prev_p[Lp - overlap:]) and
                        np.array_equal(cur_v[:overlap], self.prev_v[Lp - overlap:])):
                    n_new = L - overlap
                    break
        self.prev_p = cur_p
        self.prev_v = cur_v
        if n_new <= 0 or L == 0:
            return 0.0
        return float(np.sum(cur_v[L - n_new:]))

    @staticmethod
    def _ema(old, x, a):
        return x if old is None else (1 - a) * old + a * x

    def _orders_for(self, diff):
        orders = []
        side = "buy" if diff > 0 else "sell"
        rem = abs(int(diff))
        while rem > 0 and len(orders) < self.max_orders:
            q = min(rem, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            rem -= q
        return orders

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        tick = self.tick
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0))
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        flow = self._new_flow(obs.get("trade_prices") or [], obs.get("trade_volumes") or [])
        if step == 0:
            flow = 0.0

        if self.mids:
            d1 = (mid - self.mids[-1]) / tick
            self.var1 = self._ema(self.var1, d1 * d1, 0.02)
        self.flows.append(flow)
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.flows = self.flows[-400:]
            self.mids = self.mids[-400:]

        bq = float(bids[0][1]) if bids else 0.0
        aq = float(asks[0][1]) if asks else 0.0
        self.avg_bid_q = self._ema(self.avg_bid_q, bq, 0.03)
        self.avg_ask_q = self._ema(self.avg_ask_q, aq, 0.03)

        # ---------- absorption signal ----------
        sig = 0.0
        W = self.W
        if len(self.mids) > W:
            F = float(sum(self.flows[-W:]))
            dm = (mid - self.mids[-1 - W]) / tick
            self.varF = self._ema(self.varF, F * F, 0.02)
            self.varM = self._ema(self.varM, dm * dm, 0.02)
            if step > 30 and self.varF > 1e-9:
                zF = F / math.sqrt(self.varF + 1e-9)
                zM = dm / math.sqrt(self.varM + 1e-6)
                sF = 1.0 if F > 0 else (-1.0 if F < 0 else 0.0)
                eff = zM * sF  # price progress in the aggressors' direction
                # passive (absorbing) side queue strength
                if sF > 0:
                    liq = aq / (self.avg_ask_q + 1e-9)
                else:
                    liq = bq / (self.avg_bid_q + 1e-9)
                liq = min(1.5, max(0.0, liq))
                excess = max(0.0, abs(zF) - 0.7)
                stuck = max(0.0, 0.7 - eff)
                sig = -sF * excess * stuck * (0.4 + 0.6 * liq)

        self.sig_hist.append(abs(sig))
        if len(self.sig_hist) > 500:
            self.sig_hist = self.sig_hist[-500:]
        if step % 25 == 0 and len(self.sig_hist) > 60:
            nz = np.asarray(self.sig_hist[-400:])
            self.thr = max(0.05, float(np.percentile(nz, 72)))

        vol1 = math.sqrt(self.var1) if self.var1 is not None else 1.0
        vol1 = max(0.5, vol1)

        # ---------- manage existing trade ----------
        target = None
        if self.active:
            age = step - self.entry_step
            prog = (mid - self.entry_mid) * self.dir / tick
            flip = (sig != 0 and np.sign(sig) == -self.dir and abs(sig) > self.thr)
            if age >= self.hold or prog <= -self.stop_ticks or prog >= self.target_ticks or flip:
                self.active = False
                self.dir = 0
            else:
                frac = max(0.0, 1.0 - age / float(self.hold))
                target = int(round(self.dir * self.size * frac ** 0.8))

        # ---------- new entries / refresh ----------
        if abs(sig) > self.thr and step > 40:
            sdir = 1 if sig > 0 else -1
            strength = min(1.0, (abs(sig) / self.thr - 1.0) / 2.0)
            can_enter = (not self.active) or (sdir != self.dir) or \
                        (step - self.entry_step >= 2 and step - self.first_entry_step < 8)
            if can_enter:
                if not self.active or sdir != self.dir:
                    self.first_entry_step = step
                self.active = True
                self.dir = sdir
                self.size = int(min(self.max_pos, 30 + 70 * strength))
                self.hold = int(min(10, max(2, round(3 + 7 * strength))))
                self.entry_step = step
                self.entry_mid = mid
                h = math.sqrt(self.hold)
                self.stop_ticks = max(2.0, 1.8 * vol1 * h)
                self.target_ticks = max(2.0, 1.5 * vol1 * h)
                target = self.dir * self.size

        if target is None:
            # no active trade: flatten residual inventory quickly
            if pos != 0:
                step_q = max(1, int(math.ceil(abs(pos) * 0.5)))
                target = pos - int(np.sign(pos)) * step_q
            else:
                target = 0

        target = int(max(-self.max_pos, min(self.max_pos, target)))
        diff = target - pos
        if diff == 0:
            return []
        return self._orders_for(diff)
