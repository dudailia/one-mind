# Strategy: A pit-local scalper that quotes both sides at or just inside the touch, leans its quotes on order-flow and book imbalance, briefly trades with sudden one-sided bursts of forced flow, scratches any position that goes 3 ticks against it, and never holds inventory for long.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.soft_pos = max(10, int(self.max_pos * 0.5))
        self.stop_ticks = 3.0
        self.take_ticks = 2.0
        self.max_hold = 25
        self.prev_pos = 0
        self.prev_cash = None
        self.avg = 0.0
        self.hold = 0
        self.idle = 0
        self.mids = []
        self.burst_cooldown = 0

    def _r(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _flatten(self, pos, orders):
        side = "sell" if pos > 0 else "buy"
        left = abs(pos)
        while left > 0 and len(orders) < self.max_orders:
            q = min(left, self.max_q)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            left -= q
        return orders

    def on_tick(self, obs: dict) -> list:
        tick = self.tick
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        mid = obs.get("mid", None)
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []
        bb = obs.get("best_bid", None)
        ba = obs.get("best_ask", None)

        def ok(x):
            return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

        if not ok(mid):
            if ok(bb) and ok(ba):
                mid = 0.5 * (bb + ba)
            elif self.mids:
                mid = self.mids[-1]
            else:
                return []
        if not ok(bb):
            bb = mid - tick
        if not ok(ba):
            ba = mid + tick
        if ba <= bb:
            ba = bb + tick
        spread = ba - bb

        # ---- fill accounting: infer fill price from cash change ----
        if self.prev_cash is not None and pos != self.prev_pos:
            dq = pos - self.prev_pos
            px = (self.prev_cash - cash) / dq if dq != 0 else mid
            if not math.isfinite(px) or abs(px - mid) > 0.05 * mid:
                px = mid
            pp = self.prev_pos
            if pp == 0 or (pp > 0 and dq > 0) or (pp < 0 and dq < 0):
                tot = abs(pp) + abs(dq)
                self.avg = (self.avg * abs(pp) + px * abs(dq)) / tot if tot > 0 else px
            elif (pp > 0 and pos < 0) or (pp < 0 and pos > 0):
                self.avg = px
                self.hold = 0
            # reducing: average cost unchanged
            self.idle = 0
        else:
            self.idle += 1
        if pos == 0:
            self.hold = 0
            self.avg = mid
        else:
            self.hold += 1
        self.prev_pos = pos
        self.prev_cash = cash

        self.mids.append(mid)
        if len(self.mids) > 60:
            self.mids.pop(0)
        if self.burst_cooldown > 0:
            self.burst_cooldown -= 1

        # ---- read the paper: flow, burst, book imbalance ----
        vols = obs.get("trade_volumes", []) or []
        recent = np.array(vols[-12:], dtype=float) if len(vols) else np.zeros(1)
        flow = float(recent.sum() / (np.abs(recent).sum() + 1e-9))
        allv = np.abs(np.array(vols, dtype=float)) if len(vols) else np.zeros(1)
        short = np.abs(np.array(vols[-5:], dtype=float)) if len(vols) else np.zeros(1)
        base = float(allv.mean()) + 1e-9
        burst = float(short.mean()) / base
        short_flow = float(np.array(vols[-5:], dtype=float).sum() / (short.sum() + 1e-9)) if len(vols) else 0.0

        bq = sum(float(q) for _, q in bids[:3]) if bids else 0.0
        aq = sum(float(q) for _, q in asks[:3]) if asks else 0.0
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0
        sig = 0.6 * flow + 0.4 * imb

        orders = []

        # ---- risk first: cut losers fast, never sit on inventory ----
        if pos != 0:
            sgn = 1 if pos > 0 else -1
            pnl_ticks = (mid - self.avg) / tick * sgn
            adverse_flow = (sgn > 0 and sig < -0.6) or (sgn < 0 and sig > 0.6)
            if pnl_ticks <= -self.stop_ticks or self.hold > self.max_hold or \
                    (adverse_flow and pnl_ticks <= -1):
                self.idle = 0
                self.hold = 0
                return self._flatten(pos, orders)
            if abs(pos) > self.soft_pos * 1.4:
                q = min(self.max_q, abs(pos) - self.soft_pos)
                orders.append({"side": "sell" if pos > 0 else "buy", "type": "market", "qty": int(q)})
        else:
            pnl_ticks = 0.0

        # ---- someone has to get out: ride a sudden one-sided burst briefly ----
        if self.burst_cooldown == 0 and burst > 2.0 and abs(short_flow) > 0.7 and abs(pos) < self.soft_pos:
            side = "buy" if short_flow > 0 else "sell"
            if (side == "buy" and pos >= 0) or (side == "sell" and pos <= 0):
                q = max(1, self.max_q // 2)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                self.burst_cooldown = 4
                self.idle = 0

        # ---- make the market: buy the bid, sell the offer ----
        if spread > 1.5 * tick:
            bid_px = bb + tick
            ask_px = ba - tick
        else:
            bid_px = bb
            ask_px = ba
        if sig < -0.35:
            bid_px -= tick  # don't stand in front of the sellers
        if sig > 0.35:
            ask_px += tick  # don't stand in front of the buyers

        # exit leaning: get out at the touch when holding a winner or holding too long
        if pos > 0 and (pnl_ticks >= self.take_ticks or self.hold > 10):
            ask_px = max(bb + tick, min(ask_px, ba))
            if spread > 1.5 * tick:
                ask_px = bb + tick
        if pos < 0 and (pnl_ticks >= self.take_ticks or self.hold > 10):
            bid_px = min(ba - tick, max(bid_px, bb))
            if spread > 1.5 * tick:
                bid_px = ba - tick

        bid_px = self._r(bid_px)
        ask_px = self._r(ask_px)
        if ask_px <= bid_px:
            ask_px = self._r(bid_px + tick)

        inv = pos / float(self.soft_pos)
        bid_q = int(round(self.max_q * (1.0 - inv)))
        ask_q = int(round(self.max_q * (1.0 + inv)))
        bid_q = max(0, min(self.max_q, bid_q, self.max_pos - pos))
        ask_q = max(0, min(self.max_q, ask_q, self.max_pos + pos))
        if pos >= self.soft_pos:
            bid_q = 0
        if pos <= -self.soft_pos:
            ask_q = 0

        # ---- never stand idle in the pit ----
        if self.idle >= 3 and len(orders) < self.max_orders:
            if pos != 0:
                q = min(abs(pos), max(1, self.max_q // 2))
                orders.append({"side": "sell" if pos > 0 else "buy", "type": "market", "qty": int(q)})
            else:
                d = sig if abs(sig) > 0.05 else np.random.choice([-1.0, 1.0])
                orders.append({"side": "buy" if d > 0 else "sell", "type": "market", "qty": 3})
            self.idle = 0

        if bid_q > 0 and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit", "price": float(bid_px), "qty": int(bid_q)})
        if ask_q > 0 and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit", "price": float(ask_px), "qty": int(ask_q)})

        return orders
