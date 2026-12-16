# Strategy: Slow variance-ratio regime trader that measures, over a ~200-step window of mids, whether 10-step aggregated returns are persistent (variance ratio > 1) or mean-reverting (< 1), then follows or fades the volatility-normalized 30-step price move accordingly with a realized-skew tilt, executing toward a tanh target mostly with paced market orders and one-sided passive limits (never two-sided touch quoting).
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.hist_cap = 260
        self.win = 200
        self.agg = 10
        self.look = 30

        self.ref = None
        self.vr_ema = 1.0
        self.sig_ema = 0.0
        self.last_pos = 0
        self.idle = 0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        mid = obs.get("mid")
        if mid is None or not (mid == mid) or mid <= 0:
            return []
        mid = float(mid)
        pos = int(obs.get("position", 0))
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        bb = float(bb) if bb is not None else mid - self.tick
        ba = float(ba) if ba is not None else mid + self.tick
        if ba <= bb:
            bb, ba = mid - self.tick, mid + self.tick
        tp = obs.get("trade_prices") or []

        # reference-price estimate (for band safety only)
        anchor = float(np.mean(tp)) if tp else mid
        self.ref = anchor if self.ref is None else 0.99 * self.ref + 0.01 * anchor

        self.mids.append(mid)
        if len(self.mids) > self.hist_cap:
            del self.mids[: len(self.mids) - self.hist_cap]
        n = len(self.mids)

        signal = 0.0
        if n >= 25:
            arr = np.asarray(self.mids[-min(n, self.win + self.agg):], dtype=float)
            r1 = np.diff(arr)
            var1 = float(np.mean(r1 * r1)) + 1e-10
            k = self.agg if len(arr) > 2 * self.agg + 5 else 3
            rk = arr[k:] - arr[:-k]
            vark = float(np.mean(rk * rk)) + 1e-10
            vr = vark / (k * var1)
            vr = max(0.2, min(3.0, vr))
            self.vr_ema = 0.95 * self.vr_ema + 0.05 * vr

            # persistence: +1 trend-following regime, -1 mean-reverting regime
            if n >= 80:
                persist = max(-1.0, min(1.0, (self.vr_ema - 1.0) / 0.35))
            else:
                persist = -0.5

            L = min(self.look, n - 1)
            move = (arr[-1] - arr[-1 - L]) / math.sqrt(var1 * L)
            move = max(-3.0, min(3.0, move))

            # realized skewness of 1-step returns: large one-sided jumps tend to give back
            sd = math.sqrt(var1)
            r_c = r1 - float(np.mean(r1))
            skew = float(np.mean(r_c ** 3)) / (sd ** 3 + 1e-12)
            skew = max(-2.0, min(2.0, skew))

            signal = persist * move - 0.25 * skew
            # when regime is ambiguous, still lean lightly contrarian on the move
            if abs(persist) < 0.15:
                signal -= 0.3 * move

        self.sig_ema = 0.8 * self.sig_ema + 0.2 * signal
        target = int(round(self.max_pos * math.tanh(0.7 * self.sig_ema)))
        target = max(-self.max_pos, min(self.max_pos, target))

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        room_buy = self.max_pos - pos
        room_sell = self.max_pos + pos
        gap = target - pos

        lo = self.ref * 0.955
        hi = self.ref * 1.045

        def rp(p):
            p = min(max(p, lo), hi)
            return round(round(p / self.tick) * self.tick, 2)

        orders = []
        band_ok = lo < mid < hi

        if abs(gap) >= 2 and band_ok:
            # paced market execution: a quarter of the gap per step
            q = min(self.max_qty, max(1, abs(gap) // 4 + 1))
            if gap > 0 and room_buy > 0:
                orders.append({"side": "buy", "type": "market", "qty": int(min(q, room_buy))})
                room_buy -= min(q, room_buy)
            elif gap < 0 and room_sell > 0:
                orders.append({"side": "sell", "type": "market", "qty": int(min(q, room_sell))})
                room_sell -= min(q, room_sell)
            # resting limit one tick behind the touch for the remainder
            rem = abs(gap) - q
            if rem > 0 and len(orders) < self.max_orders:
                q2 = int(min(self.max_qty, rem, room_buy if gap > 0 else room_sell))
                if q2 > 0:
                    if gap > 0:
                        orders.append({"side": "buy", "type": "limit", "price": rp(bb - self.tick), "qty": q2})
                    else:
                        orders.append({"side": "sell", "type": "limit", "price": rp(ba + self.tick), "qty": q2})
        elif abs(gap) == 1:
            # small residual: rest at the touch on one side only
            if gap > 0 and room_buy > 0:
                orders.append({"side": "buy", "type": "limit", "price": rp(bb), "qty": 1})
            elif gap < 0 and room_sell > 0:
                orders.append({"side": "sell", "type": "limit", "price": rp(ba), "qty": 1})

        # activity guarantee: nudge after two flat steps
        if not any(o["type"] == "market" for o in orders) and self.idle >= 2 and band_ok:
            if gap != 0:
                d = 1 if gap > 0 else -1
            else:
                d = 1 if self.sig_ema >= 0 else -1
                if abs(pos) >= self.max_pos - 2:
                    d = -1 if pos > 0 else 1
            if d > 0 and room_buy > 0:
                orders = [o for o in orders if o["side"] != "sell"]
                orders.append({"side": "buy", "type": "market", "qty": 1})
            elif d < 0 and room_sell > 0:
                orders = [o for o in orders if o["side"] != "buy"]
                orders.append({"side": "sell", "type": "market", "qty": 1})

        return orders[: self.max_orders]
