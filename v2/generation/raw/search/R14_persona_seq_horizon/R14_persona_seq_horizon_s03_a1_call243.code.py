# Strategy: Thin-market accumulator that quietly bids into short-term weakness and seller-driven flow, then sells into bursts of aggressive buying and price excitement, with a small short when the frenzy overshoots, and holds each position roughly 1 to 10 steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.ema_fast = None
        self.ema_slow = None
        self.var = None
        self.last_pos = 0
        self.hold_age = 0
        self.unfilled = 0
        self.prev_mid = None

    def _r(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(obs.get("best_ask", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        tp = list(obs.get("trade_prices", []) or [])
        tv = list(obs.get("trade_volumes", []) or [])
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []

        if mid <= 0:
            if bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            elif tp:
                mid = float(tp[-1])
            else:
                return []
        if bb <= 0:
            bb = mid - self.tick
        if ba <= 0 or ba <= bb:
            ba = bb + self.tick

        # --- state updates ---
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
            self.var = (mid * 0.002) ** 2
            self.prev_mid = mid
        d = mid - self.prev_mid
        self.prev_mid = mid
        self.var = 0.95 * self.var + 0.05 * d * d
        self.ema_fast += 0.25 * (mid - self.ema_fast)
        self.ema_slow += 0.06 * (mid - self.ema_slow)
        vol = math.sqrt(max(self.var, (self.tick * 0.5) ** 2))

        if pos != self.last_pos:
            self.unfilled = 0
            if pos == 0 or (self.last_pos != 0 and np.sign(pos) != np.sign(self.last_pos)):
                self.hold_age = 0
            elif self.last_pos == 0:
                self.hold_age = 0
        if pos != 0:
            self.hold_age += 1
        else:
            self.hold_age = 0
        self.last_pos = pos

        # --- signals: who is showing size ---
        n = min(12, len(tv))
        if n > 0:
            recent = np.array(tv[-n:], dtype=float)
            gross = np.sum(np.abs(recent)) + 1e-9
            flow = float(np.sum(recent) / gross)  # -1..1
            buy_burst = float(np.sum(recent[-4:][recent[-4:] > 0]))
        else:
            flow = 0.0
            buy_burst = 0.0
        avg_size = float(np.mean(np.abs(tv))) if tv else 1.0

        bq = sum(float(q) for _, q in bids[:3]) if bids else 0.0
        aq = sum(float(q) for _, q in asks[:3]) if asks else 0.0
        book_imb = (bq - aq) / (bq + aq + 1e-9)

        stretch = (mid - self.ema_slow) / (vol * 3.0 + 1e-9)  # deviation from recent anchor
        if len(tp) >= 6:
            run = (float(tp[-1]) - float(tp[-6])) / (vol * 2.0 + 1e-9)
        else:
            run = 0.0

        weakness = max(0.0, -stretch) * 0.6 + max(0.0, -flow) * 0.8 + max(0.0, -run) * 0.3
        excitement = max(0.0, stretch) * 0.6 + max(0.0, flow) * 0.8 + max(0.0, run) * 0.3
        if buy_burst > 3 * avg_size:
            excitement += 0.3

        # --- target position: long bias, patient buyer ---
        if weakness > excitement and weakness > 0.35:
            target = int(min(self.max_pos, 25 + 75 * min(1.0, (weakness - 0.35) / 1.2)))
        elif excitement > weakness and excitement > 0.35:
            if excitement > 1.3:
                target = -int(min(30, 30 * (excitement - 1.3) / 1.0 + 10))
            else:
                target = int(max(0, pos * 0.3)) if pos > 0 else 0
        else:
            # neutral: let longs drift down, cover shorts
            target = int(pos * 0.6)

        # holding-period discipline: unwind after ~10 steps
        force = False
        if self.hold_age >= 8 and pos != 0:
            target = int(pos * 0.3)
            if self.hold_age >= 11:
                target = 0
                force = True

        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos
        orders = []

        if diff == 0:
            # stay active with a small quiet bid in weakness or offer in excitement
            if flow < 0 and pos < self.max_pos:
                orders.append({"side": "buy", "type": "limit", "price": self._r(bb), "qty": min(self.max_qty, 3)})
            elif flow > 0 and pos > -self.max_pos:
                orders.append({"side": "sell", "type": "limit", "price": self._r(ba), "qty": min(self.max_qty, 3)})
            self.unfilled += 1
            return orders

        self.unfilled += 1
        spread_ticks = int(round((ba - bb) / self.tick))
        need = abs(diff)

        if diff > 0:
            # buying: quiet, passive, layered at and below the bid
            aggressive = force or self.unfilled >= 4
            if aggressive:
                q = min(self.max_qty, need)
                orders.append({"side": "buy", "type": "limit", "price": self._r(ba), "qty": q})
                need -= q
            levels = [bb + self.tick if spread_ticks > 2 else bb, bb, bb - self.tick, bb - 2 * self.tick]
            for px in levels:
                if need <= 0 or len(orders) >= self.max_orders:
                    break
                q = min(self.max_qty, max(1, need // 2 if need > 10 else need))
                orders.append({"side": "buy", "type": "limit", "price": self._r(px), "qty": q})
                need -= q
        else:
            # selling into the excitement: let eager buyers lift our offers
            aggressive = force or self.unfilled >= 4 or (excitement > 1.0 and book_imb < -0.2)
            if aggressive:
                q = min(self.max_qty, need)
                orders.append({"side": "sell", "type": "limit", "price": self._r(bb), "qty": q})
                need -= q
            first = ba - self.tick if spread_ticks > 2 else ba
            levels = [first, ba, ba + self.tick, ba + 2 * self.tick]
            for px in levels:
                if need <= 0 or len(orders) >= self.max_orders:
                    break
                q = min(self.max_qty, max(1, need // 2 if need > 10 else need))
                orders.append({"side": "sell", "type": "limit", "price": self._r(px), "qty": q})
                need -= q

        return orders[: self.max_orders]
