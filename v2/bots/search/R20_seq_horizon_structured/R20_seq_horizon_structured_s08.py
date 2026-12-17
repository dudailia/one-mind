# Strategy: Follows the slow (~500-step EMA) net signed flow of LARGE trades only (sizes above the rolling 75th percentile in trade_volumes), contrasted against small-trade flow, holding the side that size-filtered "block" flow accumulates toward for ~300-1500 steps and stepping position by 1-3 shares toward a flow-proportional target.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = params.get("tick_size", 0.01)
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.prev = []
        # rolling buffer of absolute trade sizes for the size threshold
        self.buf_n = 2000
        self.buf = np.zeros(self.buf_n)
        self.buf_i = 0
        self.buf_count = 0
        self.thresh = None
        # slow accumulators (per-step EMA decay)
        self.alpha = 1.0 / 500.0
        self.l_net = 0.0
        self.l_abs = 0.0
        self.s_net = 0.0
        self.s_abs = 0.0
        # running scale of the composite signal
        self.sig_var = 0.0
        self.var_alpha = 1.0 / 3000.0
        self.n_steps = 0

    def _new_trades(self, cur):
        L = len(cur)
        P = len(self.prev)
        for n in range(0, L + 1):
            m = L - n
            if m == 0:
                return L
            if m <= P and cur[:m] == self.prev[P - m:]:
                return n
        return L

    def on_tick(self, obs: dict) -> list:
        self.n_steps += 1
        prices = obs.get("trade_prices", []) or []
        vols = obs.get("trade_volumes", []) or []
        k = min(len(prices), len(vols))
        cur = list(zip(prices[-k:] if k else [], vols[-k:] if k else []))
        n_new = self._new_trades(cur) if cur else 0
        new = cur[len(cur) - n_new:] if n_new > 0 else []
        self.prev = cur

        # update size buffer
        for _, v in new:
            a = abs(float(v))
            if a <= 0:
                continue
            self.buf[self.buf_i] = a
            self.buf_i = (self.buf_i + 1) % self.buf_n
            if self.buf_count < self.buf_n:
                self.buf_count += 1

        if self.buf_count >= 30 and (self.thresh is None or self.n_steps % 25 == 0):
            self.thresh = float(np.percentile(self.buf[:self.buf_count], 75))
        elif self.thresh is None and cur:
            self.thresh = float(np.median([abs(float(v)) for _, v in cur]))

        # split new flow into large and small trades
        ln = la = sn = sa = 0.0
        th = self.thresh if self.thresh is not None else 0.0
        for _, v in new:
            v = float(v)
            if abs(v) > th:
                ln += v
                la += abs(v)
            else:
                sn += v
                sa += abs(v)

        d = 1.0 - self.alpha
        self.l_net = self.l_net * d + ln
        self.l_abs = self.l_abs * d + la
        self.s_net = self.s_net * d + sn
        self.s_abs = self.s_abs * d + sa

        lr = self.l_net / (self.l_abs + 1e-9)
        sr = self.s_net / (self.s_abs + 1e-9)
        sig = lr - 0.5 * sr

        self.sig_var = (1.0 - self.var_alpha) * self.sig_var + self.var_alpha * sig * sig
        scale = math.sqrt(self.sig_var) if self.sig_var > 1e-12 else 0.0
        z = sig / scale if scale > 1e-6 else 0.0

        warm = min(1.0, self.n_steps / 300.0)
        target = 0.9 * self.max_pos * math.tanh(0.8 * z) * warm
        tgt = int(round(target))
        tgt = max(-self.max_pos, min(self.max_pos, tgt))

        pos = int(obs.get("position", 0))
        diff = tgt - pos
        orders = []
        if diff != 0:
            qty = min(abs(diff), 3, self.max_qty)
            # step size grows a little when far from target
            if abs(diff) > 30:
                qty = min(abs(diff), 3, self.max_qty)
            side = "buy" if diff > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": int(qty)})
        return orders
