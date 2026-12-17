# Strategy: Volume-profile acceptance trader that builds a slowly decaying traded-volume-at-price histogram from newly printed trades (~250-step memory), finds its point of control and the profile density at the current price, mean-reverts toward the point of control while price sits inside high-volume "accepted" value, but follows the move away from it when price enters thin low-volume territory, stepping inventory toward that target with small market orders plus passive two-sided quotes.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.hist = {}
        self.decay = 0.9972
        self.total_w = 0.0
        self.prev_p = []
        self.prev_v = []
        self.target_s = 0.0
        self.last_pos = None
        self.idle = 0
        self.flip = 1
        self.n = 0
        self.kernel = np.array([1.0, 2.0, 3.0, 4.0, 3.0, 2.0, 1.0])
        self.kernel = self.kernel / self.kernel.sum()

    def _new_trades(self, cur_p, cur_v):
        prev_p, prev_v = self.prev_p, self.prev_v
        m = len(prev_p)
        n = len(cur_p)
        if m == 0:
            return list(range(n))
        for s in range(0, m + 1):
            ov = m - s
            if ov > n:
                continue
            if prev_p[s:] == cur_p[:ov] and prev_v[s:] == cur_v[:ov]:
                return list(range(ov, n))
        return list(range(n))

    def _round(self, px):
        return round(round(px / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))
        if not bids or not asks:
            return []
        try:
            best_bid = float(obs.get("best_bid", bids[0][0]))
            best_ask = float(obs.get("best_ask", asks[0][0]))
        except Exception:
            return []
        if not (best_ask > best_bid > 0):
            return []
        mid = 0.5 * (best_bid + best_ask)
        self.n += 1

        # --- update volume-at-price profile with newly printed trades ---
        try:
            cur_p = [float(x) for x in (obs.get("trade_prices") or [])]
            cur_v = [float(x) for x in (obs.get("trade_volumes") or [])]
        except Exception:
            cur_p, cur_v = [], []
        L = min(len(cur_p), len(cur_v))
        cur_p, cur_v = cur_p[-L:] if L else [], cur_v[-L:] if L else []

        if self.hist:
            d = self.decay
            for k in self.hist:
                self.hist[k] *= d
            self.total_w *= d
        for i in self._new_trades(cur_p, cur_v):
            p, v = cur_p[i], abs(cur_v[i])
            if not (math.isfinite(p) and math.isfinite(v)) or p <= 0 or v <= 0:
                continue
            k = int(round(p / self.tick))
            self.hist[k] = self.hist.get(k, 0.0) + v
            self.total_w += v
        self.prev_p, self.prev_v = cur_p, cur_v

        if self.n % 25 == 0 and self.hist:
            thr = 1e-3 * max(self.hist.values())
            self.hist = {k: w for k, w in self.hist.items() if w > thr}
            self.total_w = sum(self.hist.values())

        # --- profile-based signal ---
        signal = 0.0
        if len(self.hist) >= 3 and self.total_w > 0:
            keys = list(self.hist.keys())
            kmin, kmax = min(keys), max(keys)
            mk = int(round(mid / self.tick))
            lo = min(kmin, mk) - 4
            hi = max(kmax, mk) + 4
            if hi - lo < 6000:
                arr = np.zeros(hi - lo + 1)
                for k, w in self.hist.items():
                    arr[k - lo] += w
                sm = np.convolve(arr, self.kernel, mode="same")
                smax = sm.max()
                if smax > 0:
                    poc = (int(np.argmax(sm)) + lo) * self.tick
                    prices = (np.arange(lo, hi + 1)) * self.tick
                    wsum = arr.sum()
                    mean = float((arr * prices).sum() / wsum)
                    sd = math.sqrt(max(float((arr * (prices - mean) ** 2).sum() / wsum), 0.0))
                    sd = max(sd, 2.0 * self.tick)
                    rho = float(sm[mk - lo] / smax)
                    dist = (mid - poc) / sd
                    # inside accepted value (rho high): revert to POC; thin zone (rho low): follow away
                    regime = (0.35 - rho) / 0.35
                    regime = max(-1.0, min(1.0, regime))
                    signal = math.tanh(dist / 1.2) * regime
        warm = min(1.0, self.n / 60.0)
        raw_target = 0.8 * self.max_pos * signal * warm
        self.target_s += (raw_target - self.target_s) * 0.2
        target = int(round(max(-self.max_pos, min(self.max_pos, self.target_s))))

        # --- activity tracking ---
        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        orders = []
        diff = target - pos
        if abs(diff) >= 2:
            q = min(self.max_q, max(1, int(abs(diff) * 0.4 + 0.5)))
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": q})
        elif abs(diff) == 1:
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": 1})
        elif self.idle >= 2:
            # keep-alive: small probe around the target
            side = "buy" if self.flip > 0 else "sell"
            if (side == "buy" and pos < self.max_pos) or (side == "sell" and pos > -self.max_pos):
                orders.append({"side": side, "type": "market", "qty": 1})
            self.flip = -self.flip

        # --- passive two-sided quotes, sized toward the target ---
        lean = max(-1.0, min(1.0, diff / 15.0))
        bid_q = max(1, min(self.max_q, int(round(2 + 2 * lean))))
        ask_q = max(1, min(self.max_q, int(round(2 - 2 * lean))))
        bid_px = self._round(best_bid)
        ask_px = self._round(best_ask)
        if ask_px <= bid_px:
            ask_px = round(bid_px + self.tick, 2)
        if pos + bid_q <= self.max_pos and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": bid_q})
        if pos - ask_q >= -self.max_pos and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": ask_q})
        return orders
