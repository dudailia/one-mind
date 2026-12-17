# Strategy: Short-horizon order-flow momentum that combines top-of-book depth imbalance, microprice skew and recent signed trade flow into a score, scales into positions when the score is strong, and exits on signal decay, reversal or after at most 10 steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.ema_score = 0.0
        self.alpha = 0.6
        self.hold_age = 0
        self.pos_sign = 0
        self.idle = 0
        self.base_entry = 0.30
        self.exit_thr = 0.08
        self.max_hold = 10
        self.max_step_change = 30
        self.cooldown = 0

    def _depth_imbalance(self, bids, asks, levels=3):
        bq = 0.0
        aq = 0.0
        for i, lvl in enumerate(bids[:levels]):
            bq += float(lvl[1]) / (1.0 + i)
        for i, lvl in enumerate(asks[:levels]):
            aq += float(lvl[1]) / (1.0 + i)
        tot = bq + aq
        if tot <= 0:
            return 0.0
        return (bq - aq) / tot

    def _micro_skew(self, bids, asks, spread):
        if not bids or not asks:
            return 0.0
        bp, bq = float(bids[0][0]), float(bids[0][1])
        ap, aq = float(asks[0][0]), float(asks[0][1])
        if bq + aq <= 0:
            return 0.0
        micro = (bp * aq + ap * bq) / (bq + aq)
        mid = 0.5 * (bp + ap)
        sp = max(spread, self.tick)
        return max(-1.0, min(1.0, 2.0 * (micro - mid) / sp))

    def _flow(self, vols, k=10):
        if not vols:
            return 0.0
        v = np.asarray(vols[-k:], dtype=float)
        w = np.linspace(0.5, 1.0, len(v))
        den = float(np.sum(np.abs(v) * w))
        if den <= 0:
            return 0.0
        return float(np.sum(v * w)) / den

    def on_tick(self, obs: dict) -> list:
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        spread = obs.get("spread")
        try:
            spread = float(spread)
            if not math.isfinite(spread):
                spread = self.tick
        except Exception:
            spread = self.tick

        imb = self._depth_imbalance(bids, asks)
        skew = self._micro_skew(bids, asks, spread)
        flow = self._flow(obs.get("trade_volumes") or [])

        raw = 0.4 * imb + 0.25 * skew + 0.35 * flow
        self.ema_score = self.alpha * raw + (1.0 - self.alpha) * self.ema_score
        s = self.ema_score

        # track holding age
        cur_sign = (pos > 0) - (pos < 0)
        if cur_sign != 0 and cur_sign == self.pos_sign:
            self.hold_age += 1
        elif cur_sign != 0:
            self.hold_age = 1
        else:
            self.hold_age = 0
        self.pos_sign = cur_sign
        if self.cooldown > 0:
            self.cooldown -= 1

        # adaptive entry threshold: loosens when we have been idle
        entry_thr = max(0.08, self.base_entry - 0.05 * self.idle)

        target = pos
        force = False
        if cur_sign != 0:
            if self.hold_age >= self.max_hold:
                target = 0
                force = True
                self.cooldown = 1
            elif s * cur_sign < -entry_thr:
                # reversal: flip
                mag = min(1.0, abs(s) / 0.7)
                target = int(round(-cur_sign * self.max_pos * mag))
                force = True
            elif s * cur_sign < self.exit_thr:
                target = 0
            else:
                mag = min(1.0, abs(s) / 0.7)
                desired = int(round(cur_sign * self.max_pos * mag))
                # only scale in early in the trade, otherwise scale down on decay
                if self.hold_age <= 4 or abs(desired) < abs(pos):
                    target = desired
        else:
            if self.cooldown == 0 and abs(s) > entry_thr:
                mag = min(1.0, abs(s) / 0.7)
                sgn = 1 if s > 0 else -1
                target = int(round(sgn * self.max_pos * max(0.2, mag)))

        target = max(-self.max_pos, min(self.max_pos, target))
        delta = target - pos
        cap = self.max_pos * 2 if force else self.max_step_change
        delta = max(-cap, min(cap, delta))

        orders = []
        if delta != 0:
            self.idle = 0
            side = "buy" if delta > 0 else "sell"
            remaining = abs(delta)
            aggressive = force or abs(s) > 0.45 or target == 0
            price = None
            if side == "buy" and best_ask is not None and asks:
                price = float(best_ask) if aggressive else float(best_ask)
            elif side == "sell" and best_bid is not None and bids:
                price = float(best_bid) if aggressive else float(best_bid)
            n = 0
            while remaining > 0 and n < self.max_orders:
                q = min(self.max_qty, remaining)
                if aggressive or price is None:
                    orders.append({"side": side, "type": "market", "qty": int(q)})
                else:
                    # marketable limit at the touch: crosses but caps slippage
                    orders.append({"side": side, "type": "limit",
                                   "price": round(price, 2), "qty": int(q)})
                remaining -= q
                n += 1
        else:
            self.idle += 1

        return orders
