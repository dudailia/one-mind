# Strategy: Retail squeeze-chaser that piles in with market buys when a sharp short-window up-move coincides with buyer-dominated tape, holds that conviction through dips, and only lets the position bleed down on rebounds above its fast average as the hype decays.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.hist_len = 200
        self.conviction = 0.0
        self.decay = 0.95          # half-life ~14 steps -> holds of roughly 10-50 steps
        self.ema_fast = None
        self.ema_alpha = 2.0 / (10 + 1)
        self.peak_since_entry = None

    def _vol(self):
        n = len(self.mids)
        if n < 12:
            return 0.002
        arr = np.asarray(self.mids[-100:], dtype=float)
        arr = arr[arr > 0]
        if arr.size < 12:
            return 0.002
        rets = np.diff(np.log(arr))
        v = float(np.std(rets))
        if not np.isfinite(v) or v < 1e-4:
            v = 1e-4
        return v

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        pos = int(obs.get("position", 0) or 0)

        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)

        self.mids.append(mid)
        if len(self.mids) > self.hist_len:
            self.mids = self.mids[-self.hist_len:]

        prev_ema = self.ema_fast
        if self.ema_fast is None:
            self.ema_fast = mid
        else:
            self.ema_fast += self.ema_alpha * (mid - self.ema_fast)

        if len(self.mids) < 8:
            return []

        # --- squeeze signal: sharp short-window pop + buyers hitting the ask ---
        vol = self._vol()
        ref = self.mids[-6]
        r5 = math.log(mid / ref) if ref > 0 else 0.0
        z = r5 / (vol * math.sqrt(5.0))

        tv = obs.get("trade_volumes") or []
        recent = tv[-20:]
        tot = sum(abs(float(v)) for v in recent)
        imb = (sum(float(v) for v in recent) / tot) if tot > 0 else 0.0

        pop = max(z - 0.8, 0.0) / 2.0
        flow = max(imb - 0.1, 0.0)
        sig = 0.65 * pop + 0.55 * flow
        if z < 0:
            sig *= 0.3  # buying flow into a falling tape is not a squeeze
        sig = min(max(sig, 0.0), 1.0)

        self.conviction = max(self.conviction * self.decay, sig)
        target = int(round(self.max_pos * self.conviction))
        target = max(0, min(self.max_pos, target))

        if pos > 0:
            self.peak_since_entry = mid if self.peak_since_entry is None else max(self.peak_since_entry, mid)
        else:
            self.peak_since_entry = None

        orders = []
        diff = target - pos

        if diff > 0:
            # Conviction buying: lift the offer, no hesitation.
            remaining = diff
            n = 0
            while remaining > 0 and n < min(3, self.max_orders):
                q = min(self.max_qty, remaining)
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
                remaining -= q
                n += 1
        elif diff < 0 and pos > 0:
            # Never sell into a dip: only trim when price is rebounding / above fast average.
            prices = obs.get("trade_prices") or []
            uptick = len(prices) >= 2 and float(prices[-1]) > float(prices[-2])
            above_ema = prev_ema is not None and mid >= prev_ema
            not_dip = above_ema or (uptick and mid >= self.ema_fast - 0.5 * vol * mid)
            if not_dip:
                q = min(self.max_qty, -diff, pos, 5)
                if q > 0:
                    if best_ask is not None and best_bid is not None and best_ask > best_bid > 0:
                        # sell into strength: take the bid only when the tape is green,
                        # otherwise lean on the ask one tick inside
                        if uptick:
                            orders.append({"side": "sell", "type": "market", "qty": int(q)})
                        else:
                            px = max(best_bid + self.tick, best_ask - self.tick)
                            px = round(round(px / self.tick) * self.tick, 2)
                            orders.append({"side": "sell", "type": "limit", "price": px, "qty": int(q)})
                    else:
                        orders.append({"side": "sell", "type": "market", "qty": int(q)})
        elif pos < 0:
            # This trader never shorts; cover any accidental short.
            q = min(self.max_qty, -pos)
            orders.append({"side": "buy", "type": "market", "qty": int(q)})

        return orders[: self.max_orders]
