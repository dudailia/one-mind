# Strategy: Volume-burst momentum follower that detects bursts of newly printed trade volume and takes a decaying position in the direction of the volatility-normalized price move during the burst, orthogonalized online against a mid-vs-long-EWMA z-score, plus a slow random target drift, executing passively at the touch and crossing when the target gap is large or it has been idle.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_tp = None
        self.prev_tv = None
        self.vol_fast = 0.0
        self.vol_slow = None
        self.mids = []
        self.ret_var = None
        self.ewma = None
        self.dev_var = None
        self.state = 0.0
        self.c_sz = 0.0
        self.c_zz = 1e-6
        self.res_var = None
        self.noise = 0.0
        self.idle = 0
        self.last_pos = 0

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _new_volume(self, tp, tv):
        if self.prev_tp is None:
            return 0.0
        pp, pv = self.prev_tp, self.prev_tv
        L = len(tp)
        Lp = len(pp)
        m_found = L
        for m in range(0, L + 1):
            o = L - m
            if o > Lp:
                continue
            if o == 0:
                m_found = m
                break
            if np.array_equal(tp[:o], pp[Lp - o:]) and np.array_equal(tv[:o], pv[Lp - o:]):
                m_found = m
                break
        if m_found <= 0:
            return 0.0
        return float(np.sum(np.abs(tv[L - m_found:])))

    def _logic(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        if mid <= 0:
            return []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        bb = float(bb) if bb else mid - tick
        ba = float(ba) if ba else mid + tick
        if ba <= bb:
            ba = bb + tick

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # --- new trade volume detection ---
        tp = np.asarray(obs.get("trade_prices", []) or [], dtype=float)
        tv = np.asarray(obs.get("trade_volumes", []) or [], dtype=float)
        n = min(len(tp), len(tv))
        tp = tp[len(tp) - n:]
        tv = tv[len(tv) - n:]
        nv = self._new_volume(tp, tv)
        self.prev_tp = tp.copy()
        self.prev_tv = tv.copy()

        self.vol_fast = 0.6 * self.vol_fast + 0.4 * nv
        if self.vol_slow is None:
            self.vol_slow = max(nv, 1.0)
        else:
            self.vol_slow = 0.985 * self.vol_slow + 0.015 * nv
        burst = self.vol_fast / max(self.vol_slow, 1e-6) - 1.0
        burst = max(0.0, min(3.0, burst))

        # --- price history ---
        if self.mids:
            r1 = mid - self.mids[-1]
            if self.ret_var is None:
                self.ret_var = max(r1 * r1, tick * tick)
            else:
                self.ret_var = 0.98 * self.ret_var + 0.02 * r1 * r1
        self.mids.append(mid)
        if len(self.mids) > 64:
            self.mids.pop(0)
        rsd = math.sqrt(max(self.ret_var if self.ret_var else tick * tick, tick * tick * 0.25))

        H = 8
        if len(self.mids) > H:
            mv = (mid - self.mids[-1 - H]) / (rsd * math.sqrt(H))
        else:
            mv = 0.0

        # --- burst-confirmed momentum state ---
        if burst > 0.25:
            self.state = 0.8 * self.state + 0.6 * burst * math.tanh(mv / 1.5)
        else:
            self.state *= 0.93
        self.state = max(-4.0, min(4.0, self.state))

        # --- mean-reversion factor to orthogonalize against ---
        if self.ewma is None:
            self.ewma = mid
        else:
            self.ewma = 0.99 * self.ewma + 0.01 * mid
        d = mid - self.ewma
        if self.dev_var is None:
            self.dev_var = max(d * d, (2 * tick) ** 2)
        else:
            self.dev_var = 0.99 * self.dev_var + 0.01 * d * d
        z = d / math.sqrt(max(self.dev_var, tick * tick * 0.25))

        self.c_sz = 0.98 * self.c_sz + 0.02 * self.state * z
        self.c_zz = 0.98 * self.c_zz + 0.02 * z * z
        beta = self.c_sz / max(self.c_zz, 1e-6)
        beta = max(-3.0, min(3.0, beta))
        res = self.state - beta * z
        if self.res_var is None:
            self.res_var = max(res * res, 0.25)
        else:
            self.res_var = 0.98 * self.res_var + 0.02 * res * res
        sig = res / math.sqrt(max(self.res_var, 0.05))

        # --- slow random drift ---
        self.noise = 0.95 * self.noise + 0.22 * float(np.random.randn())
        self.noise = max(-2.0, min(2.0, self.noise))

        target = 0.6 * self.max_pos * math.tanh(sig / 1.2)
        target += 0.3 * self.max_pos * math.tanh(self.noise)
        target = int(round(max(-self.max_pos, min(self.max_pos, target))))
        diff = target - pos

        orders = []

        def add(side, typ, qty, price=None):
            qty = int(min(self.max_q, qty))
            if qty <= 0 or len(orders) >= self.max_orders:
                return
            if side == "buy" and pos + qty > self.max_pos:
                qty = self.max_pos - pos
            if side == "sell" and pos - qty < -self.max_pos:
                qty = pos + self.max_pos
            if qty <= 0:
                return
            o = {"side": side, "type": typ, "qty": qty}
            if typ == "limit":
                o["price"] = self._rp(price)
            orders.append(o)

        big = abs(diff) >= 12
        if big or self.idle >= 2:
            if diff == 0:
                side = "buy" if self.noise > 0 else "sell"
                if pos >= self.max_pos:
                    side = "sell"
                elif pos <= -self.max_pos:
                    side = "buy"
                add(side, "market", 2)
            else:
                side = "buy" if diff > 0 else "sell"
                q = abs(diff) if big else max(2, min(abs(diff), 5))
                add(side, "market", q)
        else:
            if diff > 0:
                add("buy", "limit", max(1, diff), bb)
                add("sell", "limit", 2, ba + tick)
            elif diff < 0:
                add("sell", "limit", max(1, -diff), ba)
                add("buy", "limit", 2, bb - tick)
            else:
                add("buy", "limit", 2, bb)
                add("sell", "limit", 2, ba)

        return orders
