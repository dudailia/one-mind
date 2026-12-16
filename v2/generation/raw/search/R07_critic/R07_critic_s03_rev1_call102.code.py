# Strategy: Flow-absorption residual trader that learns online how much FLSH's price should move per unit of signed tape flow (Kyle-lambda regression), goes long when selling is absorbed or price rises without buyers (and short in the mirror case), orthogonalizes that signal against recent price momentum so it ignores pure trend/mean-reversion moves, and executes with market orders plus inventory-skewed passive quotes at the touch.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.ts = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.cap = 80
        # impact regression stats (long window = full tape, short window = last 15 trades)
        self.a = 0.02
        self.L_ff = 1e-6
        self.L_fp = 0.0
        self.S_ff = 1e-6
        self.S_fp = 0.0
        self.res_var_L = None
        self.res_var_S = None
        # orthogonalization vs momentum
        self.c_zr = 0.0
        self.c_rr = 1e-6
        self.var1 = None
        self.zs = 0.0
        self.last_pos = 0
        self.idle = 0
        self.flip = 1

    def _rp(self, p):
        return round(round(p / self.ts) * self.ts, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        pos = int(obs.get("position", 0))
        bb = float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(obs.get("best_ask", 0.0) or 0.0)
        mid = obs.get("mid", None)
        if mid is None or not math.isfinite(float(mid)) or float(mid) <= 0:
            if bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            elif self.mids:
                mid = self.mids[-1]
            else:
                return []
        mid = float(mid)

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        self.mids.append(mid)
        if len(self.mids) > self.cap:
            self.mids = self.mids[-self.cap:]
        m = self.mids
        n = len(m)

        if n >= 2:
            r = m[-1] - m[-2]
            if self.var1 is None:
                self.var1 = max(r * r, (0.5 * self.ts) ** 2)
            else:
                self.var1 = 0.97 * self.var1 + 0.03 * r * r
        sig1 = math.sqrt(self.var1) if self.var1 else self.ts
        sig1 = max(sig1, 0.25 * self.ts)

        tp = obs.get("trade_prices", []) or []
        tv = obs.get("trade_volumes", []) or []
        k = min(len(tp), len(tv))
        z = 0.0
        a = self.a
        if k >= 6:
            P = np.asarray(tp[-k:], dtype=float)
            V = np.asarray(tv[-k:], dtype=float)
            absV = float(np.sum(np.abs(V))) + 1e-9
            # long window: whole visible tape
            F_L = float(np.sum(V)) / math.sqrt(absV)
            dP_L = float(P[-1] - P[0])
            self.L_ff = (1 - a) * self.L_ff + a * F_L * F_L
            self.L_fp = (1 - a) * self.L_fp + a * F_L * dP_L
            lamL = max(0.0, self.L_fp / (self.L_ff + 1e-12))
            resL = dP_L - lamL * F_L
            if self.res_var_L is None:
                self.res_var_L = max(resL * resL, self.ts ** 2)
            else:
                self.res_var_L = (1 - a) * self.res_var_L + a * resL * resL
            zL = resL / math.sqrt(self.res_var_L + 1e-12)
            # short window: last 15 trades
            ks = min(15, k)
            Ps = P[-ks:]
            Vs = V[-ks:]
            absVs = float(np.sum(np.abs(Vs))) + 1e-9
            F_S = float(np.sum(Vs)) / math.sqrt(absVs)
            dP_S = float(Ps[-1] - Ps[0])
            self.S_ff = (1 - a) * self.S_ff + a * F_S * F_S
            self.S_fp = (1 - a) * self.S_fp + a * F_S * dP_S
            lamS = max(0.0, self.S_fp / (self.S_ff + 1e-12))
            resS = dP_S - lamS * F_S
            if self.res_var_S is None:
                self.res_var_S = max(resS * resS, self.ts ** 2)
            else:
                self.res_var_S = (1 - a) * self.res_var_S + a * resS * resS
            zS = resS / math.sqrt(self.res_var_S + 1e-12)
            z = 0.6 * zL + 0.4 * zS
            z = max(-4.0, min(4.0, z))

        # orthogonalize against normalized 20-step price move (strip momentum / reversion content)
        h = 20
        if n > h:
            ret = (m[-1] - m[-1 - h]) / (sig1 * math.sqrt(h))
            ret = max(-5.0, min(5.0, ret))
            self.c_zr = 0.98 * self.c_zr + 0.02 * z * ret
            self.c_rr = 0.98 * self.c_rr + 0.02 * ret * ret
            b = self.c_zr / (self.c_rr + 1e-9)
            b = max(-2.0, min(2.0, b))
            z = z - b * ret

        if not math.isfinite(z):
            z = 0.0
        self.zs = 0.85 * self.zs + 0.15 * z

        if n < 30:
            target = 0
        else:
            target = int(round(self.maxp * math.tanh(0.9 * self.zs)))
        target = max(-self.maxp, min(self.maxp, target))

        orders = []
        diff = target - pos

        mq = 0
        if abs(diff) >= 8:
            mq = min(abs(diff), self.maxq)
        elif diff != 0 and self.idle >= 2:
            mq = min(abs(diff), 3)
        if mq > 0:
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(mq)})
            diff = diff - mq if diff > 0 else diff + mq
        elif self.idle >= 2:
            # keep active: nudge one share, toward flat near the limits, else alternating
            if abs(pos) >= self.maxp - 2:
                d = -1 if pos > 0 else 1
            else:
                d = self.flip
                self.flip = -self.flip
            orders.append({"side": "buy" if d > 0 else "sell", "type": "market", "qty": 1})

        if bb > 0 and ba > 0 and ba > bb:
            spread = ba - bb
            if spread > 2.5 * self.ts:
                bid_px = bb + self.ts
                ask_px = ba - self.ts
            else:
                bid_px = bb
                ask_px = ba
            skew = diff / 8.0
            bid_q = int(max(0, min(self.maxq, round(3 + skew))))
            ask_q = int(max(0, min(self.maxq, round(3 - skew))))
            if pos + bid_q > self.maxp:
                bid_q = max(0, self.maxp - pos)
            if pos - ask_q < -self.maxp:
                ask_q = max(0, self.maxp + pos)
            bid_px = self._rp(bid_px)
            ask_px = self._rp(ask_px)
            if ask_px <= bid_px:
                ask_px = self._rp(bid_px + self.ts)
            if bid_q > 0 and len(orders) < self.maxo:
                orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": bid_q})
            if ask_q > 0 and len(orders) < self.maxo:
                orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": ask_q})

        return orders[: self.maxo]
