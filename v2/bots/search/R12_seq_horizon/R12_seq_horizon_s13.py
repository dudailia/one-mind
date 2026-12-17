# Strategy: Volume-profile auction trader that builds a slowly decaying volume-at-price histogram, finds its point of control and 70% value area, follows accepted breakouts beyond the value area, fades unaccepted probes and failed auctions back toward the opposite edge, and walks its position toward a heavily smoothed target in 1-3 share steps over hundreds of steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # volume profile state (lazy exponential decay)
        self.half_life = 1500.0
        self.growth = math.exp(math.log(2.0) / self.half_life)
        self.w = 1.0
        self.hist = {}
        self.bucket = None
        self.total_raw = 0.0

        # previous trade tape for new-trade detection
        self.prev_p = []
        self.prev_v = []

        # profile summary
        self.poc = None
        self.vah = None
        self.val = None
        self.profile_ready = False

        # acceptance / excursion memories
        self.above_ema = 0.0
        self.below_ema = 0.0
        self.acc_alpha = 1.0 / 150.0

        # smoothed target and spread stats
        self.tgt_s = 0.0
        self.tgt_alpha = 1.0 / 160.0
        self.spread_ema = None

        # breathing overlay for continuous small adjustments
        self.ov_amp = 4.0
        self.ov_period = 36.0
        self.ov_phase = np.random.uniform(0, 2 * math.pi)

    # ---------- helpers ----------
    def _new_trades(self, cur_p, cur_v):
        m = len(self.prev_p)
        n = len(cur_p)
        if m == 0:
            return 0
        for k in range(m):
            L = m - k
            if L > n:
                continue
            if self.prev_p[k:] == cur_p[:L] and self.prev_v[k:] == cur_v[:L]:
                return L
        return 0

    def _add_volume(self, price, vol):
        b = int(round(price / self.bucket))
        amt = abs(vol) * self.w
        self.hist[b] = self.hist.get(b, 0.0) + amt

    def _renorm(self):
        if self.w > 1e6:
            inv = 1.0 / self.w
            newh = {}
            for k, v in self.hist.items():
                nv = v * inv
                if nv > 1e-6:
                    newh[k] = nv
            self.hist = newh
            self.w = 1.0

    def _compute_profile(self):
        if len(self.hist) < 3:
            return
        keys = sorted(self.hist.keys())
        lo, hi = keys[0], keys[-1]
        span = hi - lo + 1
        if span > 4000:
            return
        arr = np.zeros(span)
        for k, v in self.hist.items():
            arr[k - lo] = v
        total = arr.sum()
        if total <= 0:
            return
        pi = int(np.argmax(arr))
        acc = arr[pi]
        i, j = pi, pi
        target = 0.7 * total
        while acc < target and (i > 0 or j < span - 1):
            up = arr[j + 1] if j < span - 1 else -1.0
            dn = arr[i - 1] if i > 0 else -1.0
            if up >= dn:
                j += 1
                acc += up
            else:
                i -= 1
                acc += dn
        self.poc = (lo + pi) * self.bucket
        self.val = (lo + i - 0.5) * self.bucket
        self.vah = (lo + j + 0.5) * self.bucket
        self.profile_ready = True

    @staticmethod
    def _clip(x, a, b):
        return a if x < a else (b if x > b else x)

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        spread = float(obs.get("spread", 0.0) or 0.0)
        if mid <= 0:
            return []

        if self.bucket is None:
            ticks = max(1, int(round(mid * 0.0004 / self.tick)))
            self.bucket = ticks * self.tick

        if self.spread_ema is None:
            self.spread_ema = max(spread, self.tick)
        else:
            self.spread_ema += 0.02 * (max(spread, self.tick) - self.spread_ema)

        # --- update profile with new prints ---
        cur_p = [float(x) for x in obs.get("trade_prices", [])]
        cur_v = [float(x) for x in obs.get("trade_volumes", [])]
        if not self.prev_p and cur_p:
            start = 0
        else:
            start = self._new_trades(cur_p, cur_v)
        self.w *= self.growth
        for idx in range(start, len(cur_p)):
            self._add_volume(cur_p[idx], cur_v[idx])
            self.total_raw += abs(cur_v[idx])
        # light time-at-price contribution keeps profile alive in quiet tape
        self._add_volume(mid, 0.2)
        self._renorm()
        self.prev_p = cur_p
        self.prev_v = cur_v

        if step % 5 == 0 or not self.profile_ready:
            self._compute_profile()

        # --- auction logic ---
        s = 0.0
        if self.profile_ready and step >= 150:
            vah, val, poc = self.vah, self.val, self.poc
            width = max(vah - val, 2 * self.bucket)
            a = self.acc_alpha
            self.above_ema += a * ((1.0 if mid > vah else 0.0) - self.above_ema)
            self.below_ema += a * ((1.0 if mid < val else 0.0) - self.below_ema)

            if mid > vah:
                ext = (mid - vah) / width
                accept = self._clip((self.above_ema - 0.25) / 0.35, 0.0, 1.0)
                # accepted: initiative buyers in control -> follow
                s += accept * self._clip(0.5 + ext, 0.0, 1.0)
                # unaccepted probe: responsive sellers -> fade
                s -= (1.0 - accept) * 0.6 * self._clip(ext * 3.0, 0.0, 1.0)
            elif mid < val:
                ext = (val - mid) / width
                accept = self._clip((self.below_ema - 0.25) / 0.35, 0.0, 1.0)
                s -= accept * self._clip(0.5 + ext, 0.0, 1.0)
                s += (1.0 - accept) * 0.6 * self._clip(ext * 3.0, 0.0, 1.0)
            else:
                # failed auctions: re-entry after excursion -> traverse to other edge
                depth_from_top = self._clip((vah - mid) / width, 0.0, 1.0)
                depth_from_bot = self._clip((mid - val) / width, 0.0, 1.0)
                fail_up = self._clip((self.above_ema - 0.15) / 0.35, 0.0, 1.0)
                fail_dn = self._clip((self.below_ema - 0.15) / 0.35, 0.0, 1.0)
                s -= 0.8 * fail_up * self._clip(depth_from_top * 2.0, 0.0, 1.0) * (1.0 - 0.5 * depth_from_top)
                s += 0.8 * fail_dn * self._clip(depth_from_bot * 2.0, 0.0, 1.0) * (1.0 - 0.5 * depth_from_bot)
                # rotational balance: lean back toward POC
                d = (mid - poc) / (0.5 * width)
                s -= 0.3 * self._clip(d, -1.0, 1.0) * (1.0 - max(fail_up, fail_dn))

        s = self._clip(s, -1.0, 1.0)
        raw_target = 0.85 * self.max_pos * s
        self.tgt_s += self.tgt_alpha * (raw_target - self.tgt_s)

        overlay = self.ov_amp * math.sin(2.0 * math.pi * step / self.ov_period + self.ov_phase)
        desired = int(round(self.tgt_s + overlay))
        desired = max(-self.max_pos, min(self.max_pos, desired))

        gap = desired - pos
        if gap == 0:
            return []
        ag = abs(gap)
        # skip small adjustments when liquidity is unusually thin
        if spread > 4.0 * self.spread_ema and ag <= 4:
            return []
        qty = 1 if ag <= 4 else (2 if ag <= 12 else 3)
        qty = min(qty, ag, self.max_qty)

        if gap > 0:
            if best_ask is not None and best_ask > 0 and obs.get("asks"):
                return [{"side": "buy", "type": "limit", "price": round(float(best_ask), 2), "qty": qty}]
            return [{"side": "buy", "type": "market", "qty": qty}]
        else:
            if best_bid is not None and best_bid > 0 and obs.get("bids"):
                return [{"side": "sell", "type": "limit", "price": round(float(best_bid), 2), "qty": qty}]
            return [{"side": "sell", "type": "market", "qty": qty}]
