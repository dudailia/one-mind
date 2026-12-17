# Strategy: Holds 50-300 step positions that fade the drift-orthogonalised signed-jump asymmetry (upside vs downside realised semivariance not explained by net drift), sized by slow conviction and a fast confirming asymmetry, with hysteresis flips, a volatility stop and a 300-step cap.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # smoothing constants
        self.a_s = 1.0 / 100.0   # slow semivariance window
        self.a_f = 1.0 / 30.0    # fast semivariance window
        self.a_b = 1.0 / 300.0   # regression / normalisation window
        self.a_v = 1.0 / 20.0    # short vol

        self.prev_mid = None
        self.n = 0

        # slow semivariance state
        self.up_s = 0.0
        self.dn_s = 0.0
        self.m_s = 0.0
        # fast semivariance state
        self.up_f = 0.0
        self.dn_f = 0.0
        self.m_f = 0.0
        # short vol
        self.v_short = 0.0

        # online regression of SJ on drift (slow)
        self.rs = [0.0] * 5  # mean D, mean SJ, E[DD], E[D SJ], count weight
        self.rf = [0.0] * 5
        # residual normalisation
        self.zs_m = 0.0
        self.zs_v = 0.0
        self.zf_m = 0.0
        self.zf_v = 0.0

        # position state machine
        self.dir = 0
        self.hold = 0
        self.entry = None
        self.cooldown = 0

    # ------------------------------------------------------------------
    def _residual(self, st, D, SJ, a):
        st[0] += a * (D - st[0])
        st[1] += a * (SJ - st[1])
        dd = D - st[0]
        st[2] += a * (dd * dd - st[2])
        st[3] += a * (dd * (SJ - st[1]) - st[3])
        var = st[2]
        beta = st[3] / var if var > 1e-12 else 0.0
        beta = max(-20.0, min(20.0, beta))
        return (SJ - st[1]) - beta * dd

    def _z(self, x, which):
        a = self.a_b
        if which == 0:
            self.zs_m += a * (x - self.zs_m)
            d = x - self.zs_m
            self.zs_v += a * (d * d - self.zs_v)
            sd = math.sqrt(self.zs_v) if self.zs_v > 1e-12 else 0.0
        else:
            self.zf_m += a * (x - self.zf_m)
            d = x - self.zf_m
            self.zf_v += a * (d * d - self.zf_v)
            sd = math.sqrt(self.zf_v) if self.zf_v > 1e-12 else 0.0
        if sd <= 1e-9:
            return 0.0
        return max(-4.0, min(4.0, d / sd))

    # ------------------------------------------------------------------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []

        if self.prev_mid is None or self.prev_mid <= 0:
            self.prev_mid = mid
            return []
        r = math.log(mid / self.prev_mid)
        self.prev_mid = mid
        if not np.isfinite(r):
            return []
        r = max(-0.05, min(0.05, r))
        self.n += 1

        r2 = r * r
        up = r2 if r > 0 else 0.0
        dn = r2 if r < 0 else 0.0

        self.up_s += self.a_s * (up - self.up_s)
        self.dn_s += self.a_s * (dn - self.dn_s)
        self.m_s += self.a_s * (r - self.m_s)
        self.up_f += self.a_f * (up - self.up_f)
        self.dn_f += self.a_f * (dn - self.dn_f)
        self.m_f += self.a_f * (r - self.m_f)
        self.v_short += self.a_v * (r2 - self.v_short)

        eps = 1e-14
        tot_s = self.up_s + self.dn_s
        tot_f = self.up_f + self.dn_f
        SJ_s = (self.up_s - self.dn_s) / (tot_s + eps)
        SJ_f = (self.up_f - self.dn_f) / (tot_f + eps)
        D_s = self.m_s / math.sqrt(tot_s + eps)
        D_f = self.m_f / math.sqrt(tot_f + eps)

        res_s = self._residual(self.rs, D_s, SJ_s, self.a_b)
        res_f = self._residual(self.rf, D_f, SJ_f, self.a_b)
        z_s = self._z(res_s, 0)
        z_f = self._z(res_f, 1)

        if self.n < 30 or tot_s <= 0:
            return []

        # fade the unexplained jump asymmetry
        s_slow = -z_s
        s_fast = -z_f

        vol = math.sqrt(tot_s)  # per-step rms return (slow)
        vol_short = math.sqrt(max(self.v_short, eps))

        # ---------------- state machine ----------------
        if self.cooldown > 0:
            self.cooldown -= 1

        if self.dir == 0:
            if self.cooldown == 0 and abs(s_slow) > 0.4:
                self.dir = 1 if s_slow > 0 else -1
                self.hold = 0
                self.entry = mid
        else:
            self.hold += 1
            adverse = self.dir * math.log(mid / self.entry) if self.entry else 0.0
            stop = -3.5 * max(vol, 1e-5) * math.sqrt(self.hold + 25.0)
            if adverse < stop:
                self.dir = 0
                self.cooldown = 12
            elif self.hold >= 300:
                self.dir = 0
                self.cooldown = 6
            elif self.hold >= 50 and self.dir * s_slow < -0.6:
                self.dir = -self.dir
                self.hold = 0
                self.entry = mid

        # ---------------- target sizing ----------------
        if self.dir == 0:
            target = 0
        else:
            conv = max(0.0, min(1.0, self.dir * s_slow / 2.5))
            conf = max(0.0, min(1.0, 0.5 + 0.25 * self.dir * s_fast))
            mag = 20.0 + 55.0 * conv + 25.0 * conf
            vr = math.sqrt(vol / vol_short) if vol_short > 0 else 1.0
            vr = max(0.6, min(1.2, vr))
            mag = min(float(self.max_pos), mag * vr)
            # after a long hold with decayed conviction, lighten up
            if self.hold > 150 and conv < 0.1:
                mag *= 0.6
            target = self.dir * int(round(mag))

        target = max(-self.max_pos, min(self.max_pos, target))
        delta = target - pos
        if delta == 0:
            return []

        q = min(abs(delta), self.max_qty)
        side = "buy" if delta > 0 else "sell"
        orders = []
        if abs(delta) >= 6 or bb is None or ba is None or not np.isfinite(bb) or not np.isfinite(ba):
            orders.append({"side": side, "type": "market", "qty": int(q)})
        else:
            px = ba if side == "buy" else bb
            px = round(round(px / self.tick) * self.tick, 2)
            orders.append({"side": side, "type": "limit", "price": float(px), "qty": int(q)})
        return orders[: self.max_orders]
