# Strategy: Trade-urgency (sweep-depth) trader that measures how far beyond the touch each newly printed trade executed relative to the prior mid/half-spread, builds a decaying signed "price-paid urgency" signal, residualizes it online (RLS) against plain signed trade flow and short-term mid momentum, and targets a position from the leftover urgency-only information.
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
        self.prev_mid = None
        self.prev_half = None

        self.decay = 0.5 ** (1.0 / 12.0)
        self.urg = 0.0
        self.flow = 0.0

        self.mids = []
        self.ret_var = 1e-6
        self.flow_var = 1.0
        self.urg_var = 1.0
        self.res_var = 1.0

        self.w = np.zeros(3)
        self.P = np.eye(3) * 50.0
        self.lam = 0.995

        self.target_s = 0.0
        self.last_pos = None
        self.idle = 0
        self.n = 0

    def _new_trades(self, prices, vols):
        prev_p = self.prev_prices
        prev_v = self.prev_vols
        if not prev_p:
            return list(zip(prices, vols))
        lp = len(prev_p)
        for s in range(lp + 1):
            m = lp - s
            if m > len(prices):
                continue
            if prices[:m] == prev_p[s:] and vols[:m] == prev_v[s:]:
                return list(zip(prices[m:], vols[m:]))
        return list(zip(prices[-5:], vols[-5:]))

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        mid = float(obs.get("mid") or 0.0)
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        prices = list(obs.get("trade_prices") or [])
        vols = list(obs.get("trade_volumes") or [])
        if len(vols) != len(prices):
            k = min(len(vols), len(prices))
            prices, vols = prices[-k:], vols[-k:]

        if mid <= 0 and bb and ba:
            mid = 0.5 * (bb + ba)
        if mid <= 0:
            return []
        spread = float(obs.get("spread") or 0.0)
        if spread <= 0 and bb and ba:
            spread = ba - bb
        half = max(0.5 * spread, self.tick)

        # --- idle tracking ---
        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        # --- new trades -> urgency and flow ---
        new = self._new_trades(prices, vols)
        self.prev_prices = prices
        self.prev_vols = vols
        ref_mid = self.prev_mid if self.prev_mid else mid
        ref_half = self.prev_half if self.prev_half else half

        u_in = 0.0
        f_in = 0.0
        for p, v in new:
            if v == 0:
                continue
            sg = 1.0 if v > 0 else -1.0
            sz = math.sqrt(abs(v))
            loc = (float(p) - ref_mid) / ref_half  # in half-spreads from mid
            depth = max(-2.0, min(6.0, sg * loc))  # how deep the aggressor reached
            u_in += sg * sz * depth
            f_in += sg * sz

        self.urg = self.decay * self.urg + u_in
        self.flow = self.decay * self.flow + f_in

        # --- momentum feature ---
        self.mids.append(mid)
        if len(self.mids) > 30:
            self.mids.pop(0)
        if len(self.mids) >= 2 and self.mids[-2] > 0:
            r1 = math.log(mid / self.mids[-2])
            self.ret_var = 0.97 * self.ret_var + 0.03 * r1 * r1
        mom = 0.0
        if len(self.mids) >= 6 and self.mids[-6] > 0:
            mom = math.log(mid / self.mids[-6]) / (math.sqrt(self.ret_var * 5.0) + 1e-9)
        mom = max(-5.0, min(5.0, mom))

        self.flow_var = 0.98 * self.flow_var + 0.02 * self.flow * self.flow
        self.urg_var = 0.98 * self.urg_var + 0.02 * self.urg * self.urg
        fz = self.flow / (math.sqrt(self.flow_var) + 1e-9)
        uz = self.urg / (math.sqrt(self.urg_var) + 1e-9)
        fz = max(-5.0, min(5.0, fz))
        uz = max(-5.0, min(5.0, uz))

        # --- RLS residualization of urgency against flow + momentum ---
        x = np.array([1.0, fz, mom])
        pred = float(self.w @ x)
        err = uz - pred
        Px = self.P @ x
        denom = self.lam + float(x @ Px)
        k = Px / denom
        self.w = self.w + k * err
        self.P = (self.P - np.outer(k, Px)) / self.lam
        if not np.all(np.isfinite(self.P)) or np.abs(self.P).max() > 1e6:
            self.P = np.eye(3) * 50.0
            self.w = np.zeros(3)

        self.res_var = 0.98 * self.res_var + 0.02 * err * err
        rz = err / (math.sqrt(self.res_var) + 1e-9)
        rz = max(-3.0, min(3.0, rz))

        self.prev_mid = mid
        self.prev_half = half
        self.n += 1

        # --- target position ---
        raw_target = 40.0 * rz
        self.target_s = 0.6 * self.target_s + 0.4 * raw_target
        target = int(round(max(-self.max_pos, min(self.max_pos, self.target_s))))
        diff = target - pos

        orders = []
        if self.n < 3:
            return orders

        have_book = bool(bb) and bool(ba) and bb > 0 and ba > 0 and ba > bb

        if diff != 0 and (abs(diff) >= 25 or self.idle >= 2 or not have_book):
            q = min(self.max_qty, abs(diff))
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(q)})
        elif diff != 0:
            q = min(self.max_qty, abs(diff))
            if diff > 0:
                orders.append({"side": "buy", "type": "limit", "price": round(bb, 2), "qty": int(q)})
            else:
                orders.append({"side": "sell", "type": "limit", "price": round(ba, 2), "qty": int(q)})
        else:
            # at target: keep active with small dithering around target
            if self.idle >= 2:
                if abs(pos) >= self.max_pos - 2:
                    side = "sell" if pos > 0 else "buy"
                elif rz > 0.2:
                    side = "buy"
                elif rz < -0.2:
                    side = "sell"
                else:
                    side = "buy" if np.random.rand() < 0.5 else "sell"
                orders.append({"side": side, "type": "market", "qty": 2})
            elif have_book:
                orders.append({"side": "buy", "type": "limit", "price": round(bb, 2), "qty": 2})
                orders.append({"side": "sell", "type": "limit", "price": round(ba, 2), "qty": 2})

        return orders[: self.max_orders]
