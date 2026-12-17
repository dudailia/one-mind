# Strategy: Short-horizon burst-reversal trader that fades 3-step mid-price moves (z-scored by realized volatility) and price stretches away from the recent trade VWAP, scales conviction by deep-book (levels 2-5) liquidity, decays holdings on a fixed clock, and trades toward its target every step with a mix of mid-spread limit orders and small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.rets = []
        self.hist_len = 120
        self.vol_win = 60
        self.burst_h = 3
        self.target = 0.0
        self.last_pos = 0
        self.idle = 0
        self.depth_ema = None

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _clip_qty(self, q):
        return int(max(0, min(self.max_qty, q)))

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        if bb is None or not np.isfinite(bb):
            bb = mid - self.tick
        if ba is None or not np.isfinite(ba):
            ba = mid + self.tick

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        if self.mids:
            prev = self.mids[-1]
            if prev > 0:
                self.rets.append(math.log(mid / prev))
                if len(self.rets) > self.hist_len:
                    self.rets.pop(0)
        self.mids.append(mid)
        if len(self.mids) > self.hist_len:
            self.mids.pop(0)

        # realized vol of 1-step returns
        if len(self.rets) >= 10:
            r = np.array(self.rets[-self.vol_win:])
            vol = float(np.std(r))
        else:
            vol = 0.0
        vol = max(vol, 1e-5)

        # burst signal: 3-step return z-score (contrarian)
        burst_z = 0.0
        if len(self.mids) > self.burst_h:
            br = math.log(mid / self.mids[-1 - self.burst_h])
            burst_z = br / (vol * math.sqrt(self.burst_h))

        # VWAP stretch: mid vs volume-weighted average of recent trades
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        vwap_z = 0.0
        n = min(len(tp), len(tv))
        if n >= 5:
            p = np.array(tp[-n:], dtype=float)
            w = np.abs(np.array(tv[-n:], dtype=float))
            if w.sum() > 0:
                vwap = float(np.dot(p, w) / w.sum())
                vwap_z = math.log(mid / vwap) / (vol * math.sqrt(10.0))

        # deep-book liquidity (levels 2..5): thicker book -> stronger reversal belief
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        deep = sum(q for _, q in bids[1:5]) + sum(q for _, q in asks[1:5])
        if self.depth_ema is None:
            self.depth_ema = float(deep) if deep > 0 else 1.0
        else:
            self.depth_ema = 0.95 * self.depth_ema + 0.05 * float(deep)
        liq = 1.0
        if self.depth_ema > 0:
            liq = min(1.5, max(0.5, math.sqrt((deep + 1.0) / (self.depth_ema + 1.0))))

        signal = -(0.65 * math.tanh(burst_z / 1.5) + 0.35 * math.tanh(vwap_z / 2.0)) * liq

        # target with clock-based decay of the previous target (fixed ~8-step half-life)
        raw = signal * self.max_pos * 0.8
        self.target = 0.92 * self.target * 0.9 + 0.35 * raw + 0.65 * (0.92 * self.target)
        self.target = 0.5 * self.target + 0.5 * raw
        tgt = int(round(max(-self.max_pos, min(self.max_pos, self.target))))

        gap = tgt - pos
        orders = []
        spread = max(ba - bb, self.tick)

        # keep active: if idle, nudge toward target (or flatten) with a small market order
        if gap == 0 and self.idle >= 2:
            gap = -int(np.sign(pos)) * 2 if pos != 0 else (2 if signal > 0 else -2)

        if gap == 0:
            return []

        side = "buy" if gap > 0 else "sell"
        absgap = abs(gap)

        # aggressive part: take liquidity for the part of the gap driven by strong bursts
        urgency = min(1.0, abs(burst_z) / 3.0)
        mkt_qty = self._clip_qty(math.ceil(absgap * (0.3 + 0.5 * urgency)))
        if self.idle >= 2:
            mkt_qty = max(mkt_qty, min(absgap, 2))
        mkt_qty = min(mkt_qty, absgap)
        if mkt_qty > 0:
            orders.append({"side": side, "type": "market", "qty": mkt_qty})

        # passive remainder: improve inside spread if possible, else join touch
        rem = absgap - mkt_qty
        while rem > 0 and len(orders) < self.max_orders:
            q = self._clip_qty(rem)
            if q <= 0:
                break
            if side == "buy":
                px = bb + self.tick if spread > 2 * self.tick else bb
                px = min(px, ba - self.tick)
            else:
                px = ba - self.tick if spread > 2 * self.tick else ba
                px = max(px, bb + self.tick)
            orders.append({"side": side, "type": "limit", "price": self._round(px), "qty": q})
            rem -= q

        return orders[: self.max_orders]
