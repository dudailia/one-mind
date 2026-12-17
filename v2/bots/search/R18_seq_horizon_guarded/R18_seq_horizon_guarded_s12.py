# Strategy: Volume-profile value-migration trader that builds a slowly decaying volume/time-at-price profile, rides the direction in which recently transacted value (fast VWAP) migrates away from the long-run point of control, fades thin low-volume excursions outside the value area, and holds each direction for roughly 300-1500 steps while resizing in small steps by local profile density.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxpos = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxorders = int(params.get("max_orders_per_tick", 10))

        # slow volume profile (tick bin -> weight), decaying via growing multiplier
        self.prof = {}
        self.g = 1.0
        self.g_step = math.exp(1.0 / 1500.0)
        # fast VWAP (~400-step decay)
        self.f_decay = math.exp(-1.0 / 400.0)
        self.fpv = 0.0
        self.fv = 0.0

        self.ptp = []
        self.ptv = []
        self.n = 0
        self.last_mid = None

        # cached profile statistics
        self.poc = None
        self.hw = None
        self.sm_arr = None
        self.sm_kmin = 0
        self.sm_max = 1.0

        # signal / state
        self.score = 0.0
        self.dir = 0
        self.age = 0
        self.entry = None
        self.tgt_s = 0.0
        self.breath = 0
        self.kernel = np.array([1.0, 2.0, 3.0, 4.0, 3.0, 2.0, 1.0])
        self.kernel = self.kernel / self.kernel.sum()

    # ---------- helpers ----------
    def _new_trades(self, tp, tv):
        n = len(tp)
        pp, pv = self.ptp, self.ptv
        if not pp:
            return 0
        m = min(len(pp), n)
        for k in range(m, 0, -1):
            if pp[-k:] == tp[:k] and pv[-k:] == tv[:k]:
                return k
        return 0

    def _add(self, price, w):
        b = int(round(price / self.tick))
        self.prof[b] = self.prof.get(b, 0.0) + w * self.g

    def _rescale(self):
        g = self.g
        tot = 0.0
        newp = {}
        for k, v in self.prof.items():
            v2 = v / g
            if v2 > 1e-7:
                newp[k] = v2
                tot += v2
        self.prof = newp
        self.g = 1.0

    def _stats(self):
        if len(self.prof) < 3:
            return
        keys = self.prof.keys()
        kmin = min(keys)
        kmax = max(keys)
        if kmax - kmin > 6000:
            # prune far-away stale bins
            ref = int(round(self.last_mid / self.tick)) if self.last_mid else kmax
            self.prof = {k: v for k, v in self.prof.items() if abs(k - ref) < 3000}
            keys = self.prof.keys()
            kmin = min(keys)
            kmax = max(keys)
        arr = np.zeros(kmax - kmin + 1)
        for k, v in self.prof.items():
            arr[k - kmin] += v
        tot = arr.sum()
        if tot <= 0:
            return
        sm = np.convolve(arr, self.kernel, mode="same")
        ip = int(np.argmax(sm))
        cum = np.cumsum(arr) / tot
        lo = int(np.searchsorted(cum, 0.15))
        hi = int(np.searchsorted(cum, 0.85))
        self.poc = (kmin + ip) * self.tick
        val = (kmin + lo) * self.tick
        vah = (kmin + hi) * self.tick
        self.hw = max((vah - val) / 2.0, 3 * self.tick)
        self.sm_arr = sm
        self.sm_kmin = kmin
        self.sm_max = max(float(sm[ip]), 1e-12)

    def _density(self, price):
        if self.sm_arr is None:
            return 0.5
        i = int(round(price / self.tick)) - self.sm_kmin
        if i < 0 or i >= len(self.sm_arr):
            return 0.0
        return float(min(1.0, self.sm_arr[i] / self.sm_max))

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if mid is None or not isinstance(mid, (int, float)) or not math.isfinite(mid) or mid <= 0:
            if bb and ba and math.isfinite(bb) and math.isfinite(ba):
                mid = 0.5 * (bb + ba)
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        pos = int(obs.get("position", 0))
        self.n += 1

        # ----- update profile with new trades -----
        tp = list(obs.get("trade_prices", []) or [])
        tv = list(obs.get("trade_volumes", []) or [])
        L = min(len(tp), len(tv))
        tp, tv = tp[:L], tv[:L]
        k = self._new_trades(tp, tv)
        self.g *= self.g_step
        self.fpv *= self.f_decay
        self.fv *= self.f_decay
        vol_sum = 0.0
        for i in range(k, L):
            p = tp[i]
            v = abs(tv[i])
            if p is None or not math.isfinite(p) or p <= 0 or v <= 0:
                continue
            self._add(p, v)
            self.fpv += p * v
            self.fv += v
            vol_sum += v
        self.ptp, self.ptv = tp, tv
        # time-at-price component (keeps profile alive without trades)
        self._add(mid, 0.5)
        self.fpv += mid * 0.05
        self.fv += 0.05
        if self.g > 1e8:
            self._rescale()

        if self.n % 5 == 1 or self.poc is None:
            self._stats()

        # ----- tick breathing (small inventory adjustments) -----
        if self.last_mid is not None:
            dm = mid - self.last_mid
            if dm > 1e-12:
                self.breath -= 1
            elif dm < -1e-12:
                self.breath += 1
            self.breath = max(-2, min(2, self.breath))
        self.last_mid = mid

        if self.poc is None:
            return []

        # ----- signal -----
        hw = self.hw
        vwap_f = self.fpv / self.fv if self.fv > 0 else mid
        mig = max(-2.0, min(2.0, (vwap_f - self.poc) / hw)) / 2.0
        loc = (mid - self.poc) / hw
        d = self._density(mid)
        outside = max(0.0, abs(loc) - 1.0)
        rej = -math.copysign(1.0, loc) * min(1.0, outside) * (1.0 - d) if outside > 0 else 0.0
        raw = 0.9 * mig + 0.7 * rej * (1.0 - min(1.0, abs(mig) * 1.5))
        a = 1.0 / 100.0
        self.score += a * (raw - self.score)
        s = self.score

        # ----- direction state machine -----
        warm = self.n >= 60
        if self.dir == 0:
            if warm:
                sg = s if abs(s) > 1e-6 else mig
                self.dir = 1 if sg >= 0 else -1
                self.age = 0
                self.entry = mid
        else:
            self.age += 1
            sd = s * self.dir
            adverse = (self.entry - mid) * self.dir if self.entry is not None else 0.0
            flip = False
            if self.age >= 300 and sd < -0.15:
                flip = True
            elif self.age >= 80 and sd < -0.5:
                flip = True
            elif self.age >= 80 and adverse > 3.0 * hw and sd < 0:
                flip = True
            if flip:
                self.dir = -self.dir
                self.age = 0
                self.entry = mid
            elif self.age >= 1500:
                if sd < 0.1:
                    self.dir = -self.dir
                else:
                    self.tgt_s *= 0.5
                self.age = 0
                self.entry = mid

        if self.dir == 0:
            return []

        # ----- sizing -----
        sd = max(0.0, s * self.dir)
        conv = min(1.0, 0.3 + 0.7 * sd / 0.4)
        factor = 0.8 + 0.4 * (1.0 - d)
        core = self.dir * min(float(self.maxpos), self.maxpos * conv * factor)
        self.tgt_s += (core - self.tgt_s) / 40.0

        desired = int(round(self.tgt_s + self.breath))
        desired = max(-self.maxpos, min(self.maxpos, desired))
        diff = desired - pos
        orders = []
        if diff != 0:
            qty = min(abs(diff), 3, self.maxq)
            if qty > 0:
                orders.append({"side": "buy" if diff > 0 else "sell",
                               "type": "market", "qty": int(qty)})
        return orders
