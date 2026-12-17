# Strategy: Deep-book pressure trader that ignores price history and instead trades on short-lived changes in the level 2-5 depth imbalance and fades unusually large block prints, stepping toward a fast-decaying target with small market orders plus skewed two-sided touch quotes and an anti-idle nudge.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.imb_fast = None
        self.imb_slow = None
        self.diff_var = 1e-3
        self.last_pos = 0
        self.idle = 0
        self.tgt_cap = 60.0

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _q(self, q):
        return int(max(0, min(self.max_qty, int(q))))

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        mid = obs.get("mid")
        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if bb is None or not np.isfinite(bb) or bb <= 0:
            bb = mid - self.tick
        if ba is None or not np.isfinite(ba) or ba <= 0:
            ba = mid + self.tick
        pos = int(obs.get("position", 0))

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # --- Signal 1: change in deep-book (levels 2-5) imbalance ---
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        db = float(sum(q for _, q in bids[1:5]))
        da = float(sum(q for _, q in asks[1:5]))
        imb = (db - da) / (db + da) if (db + da) > 0 else 0.0
        if self.imb_fast is None:
            self.imb_fast = imb
            self.imb_slow = imb
        self.imb_fast = 0.6 * self.imb_fast + 0.4 * imb
        self.imb_slow = 0.93 * self.imb_slow + 0.07 * imb
        d = self.imb_fast - self.imb_slow
        self.diff_var = 0.97 * self.diff_var + 0.03 * d * d
        dz = d / math.sqrt(max(self.diff_var, 1e-6))
        s1 = math.tanh(dz / 1.5)

        # --- Signal 2: fade abnormally large recent block prints ---
        tv = obs.get("trade_volumes") or []
        s2 = 0.0
        if len(tv) >= 10:
            v = np.array(tv, dtype=float)
            med = float(np.median(np.abs(v)))
            med = max(med, 1.0)
            recent = v[-5:]
            big = recent[np.abs(recent) > 2.5 * med]
            if big.size > 0:
                s2 = -math.tanh(float(big.sum()) / (4.0 * med))

        signal = 0.6 * s1 + 0.4 * s2
        tgt = int(round(max(-self.tgt_cap, min(self.tgt_cap, signal * self.tgt_cap))))
        gap = tgt - pos

        orders = []
        spread = max(ba - bb, self.tick)

        # aggressive component for meaningful gaps
        mkt_side = None
        if abs(gap) >= 6:
            mkt_side = "buy" if gap > 0 else "sell"
            mq = self._q(min(abs(gap) // 2, 6))
            if mq > 0:
                orders.append({"side": mkt_side, "type": "market", "qty": mq})
                gap -= mq if gap > 0 else -mq
        elif self.idle >= 3:
            # anti-idle nudge: toward target, else toward flat, else by signal sign
            if gap != 0:
                dirn = 1 if gap > 0 else -1
            elif pos != 0:
                dirn = -1 if pos > 0 else 1
            else:
                dirn = 1 if signal >= 0 else -1
            mkt_side = "buy" if dirn > 0 else "sell"
            orders.append({"side": mkt_side, "type": "market", "qty": 2})
            gap -= 2 * dirn

        # skewed two-sided passive quotes at/inside the touch
        base = 3
        bq = base + max(0, gap)
        aq = base + max(0, -gap)
        if pos > 70:
            bq = 0
        if pos < -70:
            aq = 0
        if spread > 2 * self.tick:
            bpx = bb + self.tick
            apx = ba - self.tick
        else:
            bpx = bb
            apx = ba
        if apx <= bpx:
            bpx, apx = bb, ba

        while bq > 0 and len(orders) < self.max_orders:
            q = self._q(bq)
            if q <= 0:
                break
            orders.append({"side": "buy", "type": "limit", "price": self._round(bpx), "qty": q})
            bq -= q
        while aq > 0 and len(orders) < self.max_orders:
            q = self._q(aq)
            if q <= 0:
                break
            orders.append({"side": "sell", "type": "limit", "price": self._round(apx), "qty": q})
            aq -= q

        return orders[: self.max_orders]
