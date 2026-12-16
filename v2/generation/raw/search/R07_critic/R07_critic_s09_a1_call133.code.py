# Strategy: Kalman local-linear-trend tracker that filters the microprice into a latent level and drift, combines the drift t-statistic with a fade of the filter innovation and a depth-withdrawal signal (which side of the 5-level book is being pulled), and steers a tanh-shaped target inventory with passive quotes plus small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Kalman state: [level, drift]
        self.x = None
        self.P = None
        self.sigma2 = None
        self.prev_mid = None

        # depth-withdrawal tracking
        self.prev_bid_depth = None
        self.prev_ask_depth = None
        self.withdraw_ema = 0.0
        self.withdraw_var = 1.0

        # innovation normalisation
        self.innov_ema = 0.0

        # reference price estimate for band safety
        self.ref = None

        self.last_pos = 0
        self.idle = 0

    def _micro(self, obs):
        bb, ba = obs.get("best_bid"), obs.get("best_ask")
        bids, asks = obs.get("bids") or [], obs.get("asks") or []
        mid = float(obs.get("mid"))
        if bids and asks and bb is not None and ba is not None:
            qb = float(bids[0][1])
            qa = float(asks[0][1])
            if qb + qa > 0:
                return (float(ba) * qb + float(bb) * qa) / (qb + qa)
        return mid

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
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        bb = float(bb) if bb is not None else mid - self.tick
        ba = float(ba) if ba is not None else mid + self.tick
        spread = max(ba - bb, self.tick)
        tp = obs.get("trade_prices") or []

        # reference price estimate
        if tp:
            m = float(np.mean(tp))
            self.ref = m if self.ref is None else 0.97 * self.ref + 0.03 * m
        elif self.ref is None:
            self.ref = mid

        # volatility estimate
        if self.prev_mid is None:
            self.prev_mid = mid
            self.sigma2 = (0.5 * self.tick) ** 2 + 1e-8
        d = mid - self.prev_mid
        self.sigma2 = 0.97 * self.sigma2 + 0.03 * (d * d + 0.05 * self.tick ** 2)
        self.prev_mid = mid
        s2 = max(self.sigma2, 1e-8)

        # Kalman filter on microprice
        z = self._micro(obs)
        if self.x is None:
            self.x = np.array([z, 0.0])
            self.P = np.array([[s2, 0.0], [0.0, 0.01 * s2]])
        F = np.array([[1.0, 1.0], [0.0, 1.0]])
        Q = np.array([[0.4 * s2, 0.0], [0.0, 0.004 * s2]])
        xp = F @ self.x
        Pp = F @ self.P @ F.T + Q
        R = max(0.3 * s2, 0.25 * (spread / 2.0) ** 2) + 1e-10
        S = Pp[0, 0] + R
        K = Pp[:, 0] / S
        innov = z - xp[0]
        self.x = xp + K * innov
        self.P = Pp - np.outer(K, Pp[0, :])
        self.P = 0.5 * (self.P + self.P.T)
        if self.P[1, 1] <= 0 or self.P[0, 0] <= 0:
            self.P = np.array([[s2, 0.0], [0.0, 0.01 * s2]])

        drift = self.x[1]
        drift_t = drift / math.sqrt(max(self.P[1, 1], 1e-12))
        drift_t = max(-6.0, min(6.0, drift_t))

        # innovation / deviation fade: how far the raw mid sits from filtered level
        dev = (mid - self.x[0]) / math.sqrt(s2)
        dev = max(-5.0, min(5.0, dev))
        self.innov_ema = 0.7 * self.innov_ema + 0.3 * dev

        # depth withdrawal: liquidity pulled on ask side (or added on bid) -> bullish
        bid_depth = float(sum(q for _, q in bids[:5])) if bids else 0.0
        ask_depth = float(sum(q for _, q in asks[:5])) if asks else 0.0
        if self.prev_bid_depth is None:
            self.prev_bid_depth, self.prev_ask_depth = bid_depth, ask_depth
        dbid = bid_depth - self.prev_bid_depth
        dask = ask_depth - self.prev_ask_depth
        self.prev_bid_depth, self.prev_ask_depth = bid_depth, ask_depth
        w = dbid - dask
        self.withdraw_ema = 0.8 * self.withdraw_ema + 0.2 * w
        self.withdraw_var = 0.98 * self.withdraw_var + 0.02 * w * w
        wz = self.withdraw_ema / math.sqrt(max(self.withdraw_var, 1e-6))
        wz = max(-4.0, min(4.0, wz))

        # combine signals
        signal = 0.35 * drift_t - 0.45 * self.innov_ema + 0.4 * wz
        target = int(round(self.max_pos * math.tanh(0.6 * signal)))
        target = max(-self.max_pos, min(self.max_pos, target))

        # activity tracking
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        orders = []
        gap = target - pos
        room_buy = self.max_pos - pos
        room_sell = self.max_pos + pos

        lo = self.ref * 0.955
        hi = self.ref * 1.045

        def rp(p):
            p = min(max(p, lo), hi)
            return round(round(p / self.tick) * self.tick, 2)

        used_buy = 0
        used_sell = 0

        # aggressive chase for large gaps, or forced nudge when idle
        mkt_qty = 0
        if abs(gap) >= 3:
            mkt_qty = min(self.max_qty, abs(gap) // 2 + 1)
        elif self.idle >= 2:
            mkt_qty = 1
            if gap == 0:
                gap = 1 if signal >= 0 else -1
                if (gap > 0 and room_buy <= 0) or (gap < 0 and room_sell <= 0):
                    gap = -gap
        if mkt_qty > 0:
            if gap > 0 and room_buy > 0:
                q = min(mkt_qty, room_buy)
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
                used_buy += q
            elif gap < 0 and room_sell > 0:
                q = min(mkt_qty, room_sell)
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                used_sell += q

        # passive quotes skewed toward target
        improve = spread > 1.5 * self.tick
        bid_px = bb + (self.tick if improve and gap > 0 else 0.0)
        ask_px = ba - (self.tick if improve and gap < 0 else 0.0)
        if bid_px >= ask_px:
            bid_px, ask_px = bb, ba
        base = 3
        bq = base + max(0, gap) // 2
        aq = base + max(0, -gap) // 2
        if gap < -10:
            bq = 1
        if gap > 10:
            aq = 1
        bq = int(min(self.max_qty, bq, max(0, room_buy - used_buy)))
        aq = int(min(self.max_qty, aq, max(0, room_sell - used_sell)))
        if bq > 0 and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit", "price": rp(bid_px), "qty": bq})
        if aq > 0 and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit", "price": rp(ask_px), "qty": aq})

        # second-level passive layer on target side
        if len(orders) < self.max_orders:
            if gap > 5 and room_buy - used_buy - bq > 0:
                q = int(min(self.max_qty, gap // 3, room_buy - used_buy - bq))
                if q > 0:
                    orders.append({"side": "buy", "type": "limit", "price": rp(bb - self.tick), "qty": q})
            elif gap < -5 and room_sell - used_sell - aq > 0:
                q = int(min(self.max_qty, (-gap) // 3, room_sell - used_sell - aq))
                if q > 0:
                    orders.append({"side": "sell", "type": "limit", "price": rp(ba + self.tick), "qty": q})

        return orders
