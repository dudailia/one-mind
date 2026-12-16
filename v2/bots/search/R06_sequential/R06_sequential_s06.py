# Strategy: Block-print informed trader that separates large trades (above a rolling size percentile) from small trades, follows large-print flow while fading small-print flow over a ~30-step horizon, flips to fading block flow when the price does not confirm it (absorption), and works toward the target with skewed passive quotes plus small market orders whenever idle.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_p = []
        self.prev_v = []
        self.size_hist = np.zeros(400)
        self.size_n = 0
        self.size_i = 0

        hl = 30.0
        self.decay = 0.5 ** (1.0 / hl)
        self.big_flow = 0.0
        self.small_flow = 0.0
        self.big_scale = 1.0
        self.small_scale = 1.0
        self.mid_drift = 0.0
        self.var = 0.0
        self.last_mid = None

        self.ref_hist = []
        self.last_pos = 0
        self.idle = 0

    # ---------- helpers ----------
    def _new_trades(self, tp, tv):
        pp, pv = self.prev_p, self.prev_v
        n_prev = len(pp)
        n_cur = len(tp)
        if n_prev == 0:
            return tp[-5:], tv[-5:]
        if n_prev == n_cur and pp == tp and pv == tv:
            return [], []
        for s in range(0, n_prev + 1):
            k = n_prev - s
            if k > n_cur:
                continue
            if k == 0:
                break
            if pp[s:] == tp[:k] and pv[s:] == tv[:k]:
                return tp[k:], tv[k:]
        return tp[-10:], tv[-10:]

    def _threshold(self):
        if self.size_n < 20:
            if self.size_n == 0:
                return 1e18
            return float(np.median(self.size_hist[: self.size_n])) * 1.5
        return float(np.percentile(self.size_hist[: self.size_n], 80))

    def _clip_price(self, px, ref):
        if ref is not None and ref > 0:
            lo = ref * 0.955
            hi = ref * 1.045
            px = min(max(px, lo), hi)
        return round(round(px / self.tick) * self.tick, 2)

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = float(obs.get("mid") or 0.0)
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        tp = list(obs.get("trade_prices") or [])
        tv = list(obs.get("trade_volumes") or [])
        n = min(len(tp), len(tv))
        tp, tv = tp[-n:] if n else [], tv[-n:] if n else []

        if bb is None or ba is None or bb <= 0 or ba <= 0 or ba <= bb:
            if mid > 0:
                bb = mid - self.tick
                ba = mid + self.tick
            else:
                return []
        if mid <= 0:
            mid = 0.5 * (bb + ba)
        spread = ba - bb

        # position change bookkeeping
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # volatility and drift
        if self.last_mid is not None:
            dm = mid - self.last_mid
            self.var = 0.95 * self.var + 0.05 * dm * dm
            self.mid_drift = self.mid_drift * self.decay + dm
        self.last_mid = mid
        vol = math.sqrt(self.var) if self.var > 0 else self.tick

        # new trades -> classify by size
        new_p, new_v = self._new_trades(tp, tv)
        self.prev_p, self.prev_v = tp, tv

        self.big_flow *= self.decay
        self.small_flow *= self.decay
        thr = self._threshold()
        for p, v in zip(new_p, new_v):
            a = abs(float(v))
            if a <= 0:
                continue
            if a >= thr:
                self.big_flow += float(v)
                self.big_scale = 0.98 * self.big_scale + 0.02 * a
            else:
                self.small_flow += float(v)
                self.small_scale = 0.98 * self.small_scale + 0.02 * a
            self.size_hist[self.size_i] = a
            self.size_i = (self.size_i + 1) % len(self.size_hist)
            self.size_n = min(self.size_n + 1, len(self.size_hist))
            self.ref_hist.append(float(p))
        if len(self.ref_hist) > 600:
            self.ref_hist = self.ref_hist[-600:]
        ref = float(np.mean(self.ref_hist[-300:])) if self.ref_hist else mid

        # signal: follow blocks, fade small prints
        big_sig = math.tanh(self.big_flow / (4.0 * max(self.big_scale, 1e-9)))
        small_sig = math.tanh(self.small_flow / (8.0 * max(self.small_scale, 1e-9)))
        sig = big_sig - 0.35 * small_sig

        # absorption check: price failing to confirm block flow -> fade it
        conf = self.mid_drift / (vol * math.sqrt(30.0) + 1e-12)
        if big_sig * conf < -0.6 and abs(big_sig) > 0.3:
            sig = -0.6 * big_sig - 0.35 * small_sig

        sig = max(-1.0, min(1.0, sig))
        target = int(round(sig * 0.8 * self.max_pos))
        target = max(-self.max_pos, min(self.max_pos, target))
        gap = target - pos

        orders = []
        used_market = False

        # large gap -> aggress
        if abs(gap) >= 15:
            q = min(abs(gap) // 2 + 1, self.max_q)
            orders.append({"side": "buy" if gap > 0 else "sell", "type": "market", "qty": int(q)})
            used_market = True
            gap -= q if gap > 0 else -q
        elif self.idle >= 2:
            # avoid idling: small nudge toward target (or random if flat on target)
            if gap != 0:
                q = max(1, min(abs(gap), 3))
                side = "buy" if gap > 0 else "sell"
            else:
                q = 1
                if pos > 0:
                    side = "sell"
                elif pos < 0:
                    side = "buy"
                else:
                    side = "buy" if np.random.rand() < 0.5 else "sell"
            orders.append({"side": side, "type": "market", "qty": int(q)})
            used_market = True
            gap -= q if side == "buy" else -q

        # passive skewed quotes
        base = 3
        bid_q = int(max(0, min(self.max_q, base + max(0, gap) // 2 - max(0, pos - target) // 4)))
        ask_q = int(max(0, min(self.max_q, base + max(0, -gap) // 2 - max(0, target - pos) // 4)))

        improve = spread > 2.5 * self.tick
        bid_px = bb + (self.tick if (improve and gap > 0) else 0.0)
        ask_px = ba - (self.tick if (improve and gap < 0) else 0.0)
        if gap < -5:
            bid_px = bb - self.tick
        if gap > 5:
            ask_px = ba + self.tick
        bid_px = self._clip_price(bid_px, ref)
        ask_px = self._clip_price(ask_px, ref)
        if bid_px >= ask_px:
            bid_px = self._clip_price(bb, ref)
            ask_px = self._clip_price(ba, ref)

        if pos + bid_q > self.max_pos:
            bid_q = max(0, self.max_pos - pos)
        if pos - ask_q < -self.max_pos:
            ask_q = max(0, self.max_pos + pos)

        if bid_q > 0 and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit", "price": float(bid_px), "qty": bid_q})
        if ask_q > 0 and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit", "price": float(ask_px), "qty": ask_q})

        return orders[: self.max_orders]
