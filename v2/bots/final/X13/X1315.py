# Strategy: Short-horizon flow-burst fader that measures the acceleration of signed trade flow (a ~2-step flow EMA minus its ~40-step baseline, normalised by its own variability), leans against sudden flow bursts expecting transient impact to revert, removes any exposure to the slow price-deviation-from-EMA factor by rolling orthogonalisation, and steps inventory quickly toward that target with small market orders plus passive touch quotes.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_prices = []
        self.prev_vols = []
        # flow acceleration state
        self.fast = 0.0
        self.slow = 0.0
        self.a_fast = 0.5
        self.a_slow = 1.0 / 40.0
        self.acc_var = 0.0
        self.a_var = 1.0 / 100.0
        # slow price-deviation factor (for orthogonalisation only)
        self.ema = None
        self.a_ema = 2.0 / 201.0
        self.dev_var = 0.0
        self.a_dev = 1.0 / 200.0
        # rolling regression of signal on deviation factor
        self.cov_sp = 0.0
        self.var_p = 0.0
        self.a_reg = 1.0 / 150.0
        self.nobs = 0
        self.last_pos = None
        self.idle = 0
        self.dither = 1

    def _new_trades(self, prices, vols):
        pp, pv = self.prev_prices, self.prev_vols
        n_prev, n_cur = len(pp), len(prices)
        if n_prev == 0:
            return list(zip(prices, vols))
        best = 0
        max_l = min(n_prev, n_cur)
        for L in range(max_l, 0, -1):
            off = n_prev - L
            ok = True
            for i in range(L):
                if pp[off + i] != prices[i] or pv[off + i] != vols[i]:
                    ok = False
                    break
            if ok:
                best = L
                break
        return list(zip(prices[best:], vols[best:]))

    def on_tick(self, obs: dict) -> list:
        prices = list(obs.get("trade_prices", []) or [])
        vols = list(obs.get("trade_volumes", obs.get("trade_vols", [])) or [])
        n = min(len(prices), len(vols))
        if n:
            prices, vols = prices[-n:], vols[-n:]
        else:
            prices, vols = [], []
        new = self._new_trades(prices, vols)
        self.prev_prices, self.prev_vols = prices, vols

        flow = 0.0
        for _, v in new:
            try:
                flow += float(v)
            except Exception:
                pass

        self.nobs += 1
        warm = self.nobs < 20

        # flow acceleration
        self.fast += self.a_fast * (flow - self.fast)
        self.slow += self.a_slow * (flow - self.slow)
        acc = self.fast - self.slow
        av = self.a_var if self.nobs > 30 else 1.0 / self.nobs
        self.acc_var += av * (acc * acc - self.acc_var)
        sd = math.sqrt(self.acc_var) if self.acc_var > 1e-12 else 0.0
        z = acc / sd if sd > 0 else 0.0
        s = -math.tanh(z / 1.2)  # fade the burst

        # slow price-deviation factor
        mid = obs.get("mid")
        try:
            mid = float(mid)
        except Exception:
            mid = None
        pz = 0.0
        if mid is not None and mid > 0 and math.isfinite(mid):
            if self.ema is None:
                self.ema = mid
            self.ema += self.a_ema * (mid - self.ema)
            dev = mid - self.ema
            ad = self.a_dev if self.nobs > 30 else 1.0 / self.nobs
            self.dev_var += ad * (dev * dev - self.dev_var)
            dsd = math.sqrt(self.dev_var) if self.dev_var > 1e-14 else 0.0
            pz = dev / dsd if dsd > 0 else 0.0
            pz = max(-4.0, min(4.0, pz))

        # orthogonalise signal against slow deviation factor
        ar = self.a_reg if self.nobs > 30 else 1.0 / self.nobs
        self.cov_sp += ar * (s * pz - self.cov_sp)
        self.var_p += ar * (pz * pz - self.var_p)
        beta = self.cov_sp / self.var_p if self.var_p > 1e-6 else 0.0
        s_res = s - beta * pz
        s_res = max(-1.0, min(1.0, s_res))

        target = 0 if warm else int(round(s_res * self.max_pos * 0.8))
        target = max(-self.max_pos, min(self.max_pos, target))

        pos = int(obs.get("position", 0) or 0)
        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        orders = []
        diff = target - pos

        if abs(diff) >= 4:
            q = min(self.max_qty, max(1, (abs(diff) + 1) // 2))
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)})
        elif self.idle >= 2:
            if diff != 0:
                side = "buy" if diff > 0 else "sell"
            else:
                side = "buy" if self.dither > 0 else "sell"
                self.dither = -self.dither
            if side == "buy" and pos >= self.max_pos:
                side = "sell"
            elif side == "sell" and pos <= -self.max_pos:
                side = "buy"
            orders.append({"side": side, "type": "market", "qty": 1})

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        try:
            bb = float(bb) if bb is not None else None
            ba = float(ba) if ba is not None else None
        except Exception:
            bb, ba = None, None
        if bb is not None and ba is not None and bb > 0 and ba > bb:
            rem = target - pos
            bq = 1 + max(0, min(self.max_qty - 1, rem // 3)) if rem > 0 else 1
            aq = 1 + max(0, min(self.max_qty - 1, (-rem) // 3)) if rem < 0 else 1
            if pos + bq <= self.max_pos:
                orders.append({"side": "buy", "type": "limit", "price": round(bb, 2), "qty": int(bq)})
            if pos - aq >= -self.max_pos:
                orders.append({"side": "sell", "type": "limit", "price": round(ba, 2), "qty": int(aq)})

        return orders[: self.max_orders]
