# Strategy: Fast Kalman "turning-point" trader that runs a local-linear-trend Kalman filter on log-mid and trades the short-term acceleration of its filtered slope t-statistic (early trend turns), lightly blended with the slope itself, stepping inventory toward a tanh-sized target with small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.x = None
        self.P = None
        self.var_r = 1e-8
        self.last_lm = None
        self.n = 0

        self.t_hist = []
        self.acc_var = 1.0
        self.acc_mean = 0.0
        self.target_s = 0.0
        self.idle = 0
        self.lag = 6

    def _kalman(self, lm):
        if self.x is None:
            self.x = np.array([lm, 0.0])
            self.P = np.array([[1e-4, 0.0], [0.0, 1e-6]])
            return
        x, P = self.x, self.P
        xp = np.array([x[0] + x[1], x[1]])
        Pp = np.array([
            [P[0, 0] + 2 * P[0, 1] + P[1, 1], P[0, 1] + P[1, 1]],
            [P[0, 1] + P[1, 1], P[1, 1]],
        ])
        v = max(self.var_r, 1e-10)
        Pp[0, 0] += 0.05 * v
        Pp[1, 1] += 0.003 * v
        R = 0.5 * v
        S = Pp[0, 0] + R
        K0 = Pp[0, 0] / S
        K1 = Pp[1, 0] / S
        innov = lm - xp[0]
        self.x = np.array([xp[0] + K0 * innov, xp[1] + K1 * innov])
        P00 = (1 - K0) * Pp[0, 0]
        P01 = (1 - K0) * Pp[0, 1]
        P11 = Pp[1, 1] - K1 * Pp[0, 1]
        self.P = np.array([[P00, P01], [P01, max(P11, 1e-14)]])

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if mid is None or not (mid > 0) or math.isnan(mid):
            if bb and ba and bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            else:
                return []
        pos = int(obs.get("position", 0))
        lm = math.log(mid)
        self.n += 1

        if self.last_lm is not None:
            r = lm - self.last_lm
            a = 0.05 if self.n > 30 else 0.3
            self.var_r = (1 - a) * self.var_r + a * r * r
        self.last_lm = lm

        self._kalman(lm)
        slope_sd = math.sqrt(max(self.P[1, 1], 1e-14))
        tstat = self.x[1] / slope_sd
        tstat = max(-10.0, min(10.0, tstat))
        self.t_hist.append(tstat)
        if len(self.t_hist) > 64:
            self.t_hist.pop(0)

        z = 0.0
        if len(self.t_hist) > self.lag:
            acc = tstat - self.t_hist[-1 - self.lag]
            self.acc_mean = 0.97 * self.acc_mean + 0.03 * acc
            d = acc - self.acc_mean
            self.acc_var = 0.97 * self.acc_var + 0.03 * d * d
            acc_n = d / math.sqrt(max(self.acc_var, 1e-6))
            acc_n = max(-4.0, min(4.0, acc_n))
            z = 0.7 * acc_n + 0.5 * math.tanh(tstat / 2.5)

        raw_target = self.max_pos * math.tanh(z / 1.6)
        if self.n < 15:
            raw_target = 0.0
        self.target_s = 0.65 * self.target_s + 0.35 * raw_target
        target = int(round(max(-self.max_pos, min(self.max_pos, self.target_s))))

        orders = []
        diff = target - pos
        if abs(diff) >= 1:
            q = min(abs(diff), self.max_qty)
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)})
            self.idle = 0
        else:
            self.idle += 1
            if self.idle >= 2:
                # keep active: nudge one share in the signal direction, or toward flat at limits
                if z >= 0 and pos < self.max_pos:
                    side = "buy"
                elif z < 0 and pos > -self.max_pos:
                    side = "sell"
                else:
                    side = "sell" if pos > 0 else "buy"
                orders.append({"side": side, "type": "market", "qty": 1})
                self.idle = 0

        # light passive quote on the signal side to improve entry cost
        if bb and ba and bb > 0 and ba > bb and len(orders) < self.max_orders:
            if z > 0.3 and pos < self.max_pos - 5:
                orders.append({"side": "buy", "type": "limit", "price": round(bb, 2), "qty": 2})
            elif z < -0.3 and pos > -self.max_pos + 5:
                orders.append({"side": "sell", "type": "limit", "price": round(ba, 2), "qty": 2})

        return orders[: self.max_orders]
