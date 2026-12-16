# Strategy: A 1992 ring jobber who follows the operator by reading step-to-step depth changes. Bids stacking up while offers vanish mean the big man is buying, so it buys behind him in chunks and holds for 10-50 steps; it gets out fast when offers start reappearing and bids get pulled, which signals distribution.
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

        self.flow_ema = 0.0          # smoothed normalized depth flow
        self.abs_net_ema = 1.0       # scale of net flow
        self.activity_ema = 1.0      # typical depth churn (for "unusual volume")
        self.last_pos = 0
        self.entry_step = -1
        self.entry_price = None
        self.side = 0
        self.idle = 0
        self.min_hold = 10
        self.max_hold = 50

    # ---------- depth-change reading ----------
    def _depth_flow(self, bids, asks):
        nb = {round(p, 4): q for p, q in bids}
        na = {round(p, 4): q for p, q in asks}
        bid_add = bid_rem = ask_add = ask_rem = 0.0
        consumed_ask = consumed_bid = 0.0
        if self.prev_bids is not None and self.prev_asks is not None:
            ob, oa = self.prev_bids, self.prev_asks
            if nb and ob:
                lo = max(min(nb.keys()), min(ob.keys()))
                new_best_bid = max(nb.keys())
                for p in set(nb.keys()) | set(ob.keys()):
                    if p < lo:
                        continue
                    d = nb.get(p, 0.0) - ob.get(p, 0.0)
                    if d > 0:
                        bid_add += d
                    else:
                        bid_rem += -d
                        if p > new_best_bid:
                            consumed_bid += -d
            if na and oa:
                hi = min(max(na.keys()), max(oa.keys()))
                new_best_ask = min(na.keys())
                for p in set(na.keys()) | set(oa.keys()):
                    if p > hi:
                        continue
                    d = na.get(p, 0.0) - oa.get(p, 0.0)
                    if d > 0:
                        ask_add += d
                    else:
                        ask_rem += -d
                        if p < new_best_ask:
                            consumed_ask += -d
        self.prev_bids, self.prev_asks = nb, na
        # Offers lifted away count extra, because that is operator buying.
        buy_p = bid_add + ask_rem + 0.5 * consumed_ask
        sell_p = ask_add + bid_rem + 0.5 * consumed_bid
        return buy_p, sell_p

    # ---------- order helpers ----------
    def _orders_toward(self, diff, obs):
        orders = []
        if diff == 0:
            return orders
        side = "buy" if diff > 0 else "sell"
        remaining = abs(int(diff))
        bb, ba = obs.get("best_bid"), obs.get("best_ask")
        n = 0
        while remaining > 0 and n < min(2, self.max_orders):
            q = min(self.max_qty, remaining)
            if side == "buy":
                if ba is not None and ba > 0 and obs.get("asks"):
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(ba + self.tick, 2), "qty": q})
                else:
                    orders.append({"side": "buy", "type": "market", "qty": q})
            else:
                if bb is not None and bb > 0 and obs.get("bids"):
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(max(bb - self.tick, self.tick), 2), "qty": q})
                else:
                    orders.append({"side": "sell", "type": "market", "qty": q})
            remaining -= q
            n += 1
        return orders

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        # Track position changes for activity and holding time.
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        new_side = (pos > 0) - (pos < 0)
        if new_side != self.side:
            if new_side != 0:
                self.entry_step = step
                self.entry_price = mid
            else:
                self.entry_step = -1
                self.entry_price = None
            self.side = new_side
        self.last_pos = pos

        # --- read the depth changes ---
        buy_p, sell_p = self._depth_flow(bids, asks)
        net = buy_p - sell_p
        churn = buy_p + sell_p
        self.abs_net_ema = 0.95 * self.abs_net_ema + 0.05 * max(abs(net), 1e-6)
        self.activity_ema = 0.97 * self.activity_ema + 0.03 * max(churn, 1e-6)
        norm = max(-3.0, min(3.0, net / (self.abs_net_ema + 1e-9)))
        # Unusual churn means someone big is at work, so the signal gets amplified.
        unusual = churn / (self.activity_ema + 1e-9)
        amp = 1.0 + 0.5 * max(0.0, min(2.0, unusual - 1.0))
        self.flow_ema = 0.7 * self.flow_ema + 0.3 * (norm * amp) / 3.0

        # Secondary inputs: resting imbalance and recent aggressor flow.
        bq = sum(q for _, q in bids)
        aq = sum(q for _, q in asks)
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0
        vols = obs.get("trade_volumes") or []
        recent = vols[-10:]
        tf = 0.0
        if recent:
            s_abs = sum(abs(v) for v in recent)
            tf = sum(recent) / s_abs if s_abs > 0 else 0.0

        score = 0.6 * self.flow_ema + 0.15 * imb + 0.25 * tf
        score = max(-1.0, min(1.0, score))

        # --- decide target ---
        age = step - self.entry_step if self.entry_step >= 0 else 0
        target = pos

        if pos == 0:
            if abs(score) > 0.2:
                sgn = 1 if score > 0 else -1
                target = sgn * int(min(self.max_pos, 30 + 70 * abs(score)))
            elif self.idle >= 2:
                # Scout position: get on board early, before the crowd.
                sgn = 1 if score > 0 else (-1 if score < 0 else (1 if np.random.rand() < 0.5 else -1))
                target = sgn * 5
        else:
            sgn = self.side
            aligned = score * sgn
            pnl_frac = 0.0
            if self.entry_price and self.entry_price > 0 and mid > 0:
                pnl_frac = sgn * (mid - self.entry_price) / self.entry_price
            distributing = aligned < -0.15
            if age >= self.max_hold:
                target = 0
            elif pnl_frac < -0.015 and age >= 3:
                target = 0  # borrowed money: cut fast when it goes wrong
            elif distributing and age >= self.min_hold:
                target = 0  # the operator is unloading, so get out now
            elif aligned < -0.45 and age >= 3:
                target = 0  # violent reversal, so leave even before min hold
            else:
                size = int(max(10, min(self.max_pos, 30 + 70 * max(0.0, aligned))))
                if distributing:
                    size = max(10, min(abs(pos), size) - 10)
                target = sgn * size

        target = int(max(-self.max_pos, min(self.max_pos, target)))
        diff = target - pos

        # Keep jobbing: never sit still for more than two steps.
        if diff == 0 and self.idle >= 2:
            if pos != 0:
                if score * self.side > 0 and abs(pos) < self.max_pos:
                    diff = self.side * min(3, self.max_pos - abs(pos))
                else:
                    diff = -self.side * min(3, max(1, abs(pos) - 5)) if abs(pos) > 5 else -pos
            else:
                diff = 5 if score >= 0 else -5

        return self._orders_toward(diff, obs)
