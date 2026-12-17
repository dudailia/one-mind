# Strategy: Online variable-order Markov (n-gram) tick-pattern forecaster that symbolizes each step into a discrete state of recent up/flat/down mid moves plus the tape's signed-flow direction, learns with exponential forgetting the mean forward 3-step return following each state (with Bayesian shrinkage and back-off to a shorter context), and steers inventory toward a tanh-scaled, self-normalized forecast using passive best-quote joins for small adjustments and market orders for large ones.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.H = 3                 # forecast horizon in steps
        self.decay = 0.995         # forgetting factor for context statistics
        self.k_full = 6.0          # shrinkage prior strength for full context
        self.k_back = 3.0          # shrinkage prior strength for back-off context

        # Full context: 3 last mid-move symbols x flow symbol -> 81 states
        self.n_full = np.zeros(81)
        self.s_full = np.zeros(81)
        # Back-off context: last mid-move symbol x flow symbol -> 9 states
        self.n_back = np.zeros(9)
        self.s_back = np.zeros(9)
        # Global drift estimate
        self.g_n = 0.0
        self.g_s = 0.0

        self.prev_mid = None
        self.syms = []             # recent mid-move symbols (0=down,1=flat,2=up)
        self.prev_trades = []
        self.hist = []             # queue of (full_ctx, back_ctx, mid)
        self.vol = self.tick       # EWMA abs one-step mid change
        self.zabs = 0.05           # EWMA |z| for self-normalization
        self.idle = 0
        self.last_pos = 0

    # ---------- helpers ----------
    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        n = len(cur)
        new_k = n
        lp = len(prev)
        for k in range(0, n + 1):
            ov = n - k
            if ov > lp:
                continue
            if ov == 0:
                new_k = k
                break
            if cur[:ov] == prev[lp - ov:]:
                new_k = k
                break
        self.prev_trades = cur
        return cur[n - new_k:] if new_k > 0 else []

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        mid = float(obs["mid"])
        pos = int(obs["position"])
        best_bid = float(obs["best_bid"])
        best_ask = float(obs["best_ask"])
        tp = obs.get("trade_prices", []) or []
        tv = obs.get("trade_volumes", []) or []

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # --- tape flow symbol ---
        new = self._new_trades(list(tp), list(tv))
        flow = 0.0
        for _, v in new:
            flow += v
        fsym = 2 if flow > 0 else (0 if flow < 0 else 1)

        # --- mid move symbol ---
        if self.prev_mid is not None and mid > 0:
            d = mid - self.prev_mid
            self.vol = 0.97 * self.vol + 0.03 * abs(d)
            thr = 0.25 * self.tick
            msym = 2 if d > thr else (0 if d < -thr else 1)
            self.syms.append(msym)
            if len(self.syms) > 3:
                self.syms.pop(0)
        self.prev_mid = mid

        z = 0.0
        if len(self.syms) == 3:
            s1, s2, s3 = self.syms[2], self.syms[1], self.syms[0]
            cfull = ((s1 * 3 + s2) * 3 + s3) * 3 + fsym
            cback = s1 * 3 + fsym

            # --- learn: resolve context from H steps ago ---
            self.hist.append((cfull, cback, mid))
            if len(self.hist) > self.H:
                of, ob, om = self.hist.pop(0)
                r = mid - om
                dcy = self.decay
                self.n_full[of] = self.n_full[of] * dcy + 1.0
                self.s_full[of] = self.s_full[of] * dcy + r
                self.n_back[ob] = self.n_back[ob] * dcy + 1.0
                self.s_back[ob] = self.s_back[ob] * dcy + r
                self.g_n = self.g_n * 0.999 + 1.0
                self.g_s = self.g_s * 0.999 + r

            # --- predict with hierarchical shrinkage ---
            g = self.g_s / (self.g_n + 20.0)
            eb = (self.s_back[cback] + self.k_back * g) / (self.n_back[cback] + self.k_back)
            ef = (self.s_full[cfull] + self.k_full * eb) / (self.n_full[cfull] + self.k_full)
            pred = ef - g * 0.5  # remove part of the global drift

            denom = self.vol * math.sqrt(self.H) + 1e-9
            z = pred / denom
            self.zabs = 0.98 * self.zabs + 0.02 * abs(z)

        # --- target inventory ---
        scale = 1.2 * self.zabs + 1e-6
        target = int(round(self.max_pos * math.tanh(z / scale)))
        target = max(-self.max_pos, min(self.max_pos, target))

        orders = []
        gap = target - pos

        if gap != 0:
            side = "buy" if gap > 0 else "sell"
            qty = min(abs(gap), self.max_qty)
            if abs(gap) >= 12 or self.idle >= 2:
                orders.append({"side": side, "type": "market", "qty": qty})
                rem = min(abs(gap) - qty, self.max_qty)
                if rem > 0:
                    px = best_bid if side == "buy" else best_ask
                    orders.append({"side": side, "type": "limit",
                                   "price": self._round(px), "qty": rem})
            else:
                spread = best_ask - best_bid
                if spread > 1.5 * self.tick:
                    px = best_bid + self.tick if side == "buy" else best_ask - self.tick
                else:
                    px = best_bid if side == "buy" else best_ask
                orders.append({"side": side, "type": "limit",
                               "price": self._round(px), "qty": qty})
        else:
            # Keep inventory fresh when the forecast is stable
            if self.idle >= 2:
                if z > 0 and pos < self.max_pos:
                    orders.append({"side": "buy", "type": "market", "qty": 1})
                elif z < 0 and pos > -self.max_pos:
                    orders.append({"side": "sell", "type": "market", "qty": 1})
                elif pos > 0:
                    orders.append({"side": "sell", "type": "market", "qty": 1})
                elif pos < 0:
                    orders.append({"side": "buy", "type": "market", "qty": 1})
                else:
                    side = "buy" if np.random.rand() < 0.5 else "sell"
                    orders.append({"side": side, "type": "market", "qty": 1})
            else:
                # passive two-sided join to pick up small fills
                if pos < self.max_pos:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._round(best_bid), "qty": 2})
                if pos > -self.max_pos:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._round(best_ask), "qty": 2})

        return orders[: self.max_orders]
