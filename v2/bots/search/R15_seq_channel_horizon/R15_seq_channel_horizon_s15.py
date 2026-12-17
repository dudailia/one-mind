# Strategy: Depth-flicker fader that measures, per book side, how much visible depth is both added and cancelled (gross churn net of trade depletion, i.e. orders that appear and then disappear without being traded) and trades against the side whose liquidity is "flickering" more than usual, holding each episode roughly 50-300 steps with signal-scaled sizing and a volatility stop.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_bids = None
        self.prev_asks = None
        self.prev_trades = None
        self.prev_mid = None

        # churn accumulators (EMAs of weighted adds / non-trade cancels per side)
        self.a_flow = 0.03
        self.Ab = 0.0
        self.Cb = 0.0
        self.Aa = 0.0
        self.Ca = 0.0

        # score normalisation
        self.s_mean = 0.0
        self.s_var = 0.01
        self.a_norm = 0.006
        self.z_slow = 0.0
        self.z_fast = 0.0

        # risk inputs
        self.vol = 0.0
        self.vol_long = 0.0
        self.spread_ema = None

        self.n = 0
        self.warmup = 40

        # episode state
        self.dir = 0
        self.age = 0
        self.entry_mid = 0.0
        self.cooldown = 0
        self.flat_age = 0
        self.min_hold = 50
        self.max_hold = 300

    # ---------- helpers ----------
    def _book(self, levels):
        d = {}
        for lv in levels or []:
            try:
                p, q = float(lv[0]), float(lv[1])
            except Exception:
                continue
            if q <= 0:
                continue
            k = int(round(p / self.tick))
            d[k] = d.get(k, 0.0) + q
        return d

    def _side_flow(self, prev, cur, is_bid):
        if not prev or not cur:
            return 0.0, 0.0
        if is_bid:
            lo = max(min(prev), min(cur))
            best = max(cur)
        else:
            hi = min(max(prev), max(cur))
            best = min(cur)
        adds = 0.0
        canc = 0.0
        for k in set(prev) | set(cur):
            if is_bid:
                if k < lo:
                    continue
                dist = best - k
            else:
                if k > hi:
                    continue
                dist = k - best
            w = 0.6 if dist <= 0 else 1.0
            dq = cur.get(k, 0.0) - prev.get(k, 0.0)
            if dq > 0:
                adds += w * dq
            elif dq < 0:
                canc += w * (-dq)
        return adds, canc

    def _new_trades(self, cur):
        prev = self.prev_trades
        if prev is None:
            return []
        m = len(prev)
        n = len(cur)
        for s in range(0, m + 1):
            ov = m - s
            if ov <= n and prev[s:] == cur[:ov]:
                return cur[ov:]
        return cur

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        pos = int(obs.get("position", 0) or 0)
        spread = float(obs.get("spread", 0.0) or 0.0)
        bids_raw = obs.get("bids") or []
        asks_raw = obs.get("asks") or []
        bids = self._book(bids_raw)
        asks = self._book(asks_raw)

        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        trades = list(zip([float(x) for x in tp], [float(x) for x in tv]))
        new = self._new_trades(trades)

        # ----- depth change decomposition -----
        if self.prev_bids is not None:
            ab, cb = self._side_flow(self.prev_bids, bids, True)
            aa, ca = self._side_flow(self.prev_asks, asks, False)
            sell_hit = sum(-v for _, v in new if v < 0)
            buy_hit = sum(v for _, v in new if v > 0)
            cb = max(0.0, cb - sell_hit)   # strip trade-driven depletion
            ca = max(0.0, ca - buy_hit)
            a = self.a_flow
            self.Ab += a * (ab - self.Ab)
            self.Cb += a * (cb - self.Cb)
            self.Aa += a * (aa - self.Aa)
            self.Ca += a * (ca - self.Ca)

            churn_b = min(self.Ab, self.Cb)
            churn_a = min(self.Aa, self.Ca)
            raw = (churn_b - churn_a) / (churn_b + churn_a + 1e-9)

            an = self.a_norm if self.n > 200 else max(self.a_norm, 1.0 / (self.n + 2))
            d = raw - self.s_mean
            self.s_mean += an * d
            self.s_var = (1 - an) * self.s_var + an * d * d
            z = d / math.sqrt(max(self.s_var, 1e-6))
            z = max(-4.0, min(4.0, z))
            self.z_slow += 0.04 * (z - self.z_slow)
            self.z_fast += 0.25 * (z - self.z_fast)

        # ----- risk inputs -----
        if self.prev_mid is not None and mid > 0:
            dm = abs(mid - self.prev_mid)
            self.vol += 0.03 * (dm - self.vol)
            self.vol_long += 0.003 * (dm - self.vol_long)
        if spread > 0:
            self.spread_ema = spread if self.spread_ema is None else self.spread_ema + 0.05 * (spread - self.spread_ema)

        self.prev_bids = bids
        self.prev_asks = asks
        self.prev_trades = trades
        if mid > 0:
            self.prev_mid = mid
        self.n += 1

        if self.n < self.warmup or mid <= 0:
            return []

        # fade the flickering side: ask flicker -> long, bid flicker -> short
        sig = -self.z_slow
        sp = self.spread_ema if self.spread_ema else max(spread, self.tick)

        # ----- episode management -----
        if self.cooldown > 0:
            self.cooldown -= 1

        if self.dir != 0:
            self.age += 1
            adverse = -self.dir * (mid - self.entry_mid)
            stop = max(4.0 * sp, 2.5 * max(self.vol, self.tick * 0.5) * math.sqrt(self.age + 10))
            if adverse > stop:
                self.dir = 0
                self.cooldown = 10
                self.flat_age = 0
            elif self.age >= self.min_hold and sig * self.dir < -0.5:
                self.dir = -self.dir
                self.age = 0
                self.entry_mid = mid
            elif self.age >= self.max_hold:
                self.dir = 0
                self.cooldown = 3
                self.flat_age = 0
        else:
            self.flat_age += 1
            th = max(0.25, 0.9 - 0.03 * self.flat_age)
            if self.cooldown == 0 and abs(sig) > th:
                self.dir = 1 if sig > 0 else -1
                self.age = 0
                self.entry_mid = mid

        # ----- target sizing -----
        if self.dir == 0:
            target = 0
        else:
            agree = self.dir * (-self.z_fast)
            frac = 0.5 + 0.3 * agree
            frac = max(0.15, min(1.0, frac))
            if self.vol_long > 0 and self.vol > 0:
                vr = self.vol / self.vol_long
                if vr > 1.0:
                    frac /= min(2.5, vr)
            target = self.dir * int(round(self.max_pos * 0.85 * frac))
            target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        if diff == 0:
            return []

        qty = min(abs(diff), self.max_qty)
        orders = []
        if diff > 0:
            if asks:
                px = round(min(asks) * self.tick + self.tick, 2)
                orders.append({"side": "buy", "type": "limit", "price": px, "qty": int(qty)})
            else:
                orders.append({"side": "buy", "type": "market", "qty": int(qty)})
        else:
            if bids:
                px = round(max(bids) * self.tick - self.tick, 2)
                orders.append({"side": "sell", "type": "limit", "price": px, "qty": int(qty)})
            else:
                orders.append({"side": "sell", "type": "market", "qty": int(qty)})
        return orders[: self.max_orders]
