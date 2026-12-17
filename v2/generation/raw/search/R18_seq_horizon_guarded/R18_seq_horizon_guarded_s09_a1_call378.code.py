# Strategy: Inventory-skewed passive liquidity provider that quotes at or inside the touch, leans its quotes and sizes against its own inventory and against sudden mid-price shocks, and turns inventory over within about 1-10 steps using a volatility-scaled holding clock and stop, with a small quote-drift taker order when it has been idle.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.prev_mid = None
        self.prev_bb = None
        self.prev_ba = None
        self.vol = None
        self.last_pos = 0
        self.entry_price = None
        self.entry_step = 0
        self.since_change = 0
        self.qhist = []

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    @staticmethod
    def _sgn(x):
        return 1 if x > 0 else (-1 if x < 0 else 0)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        tick = self.tick
        mid = obs.get("mid")
        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        mid = float(mid)
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = float(bids[0][0]) if bids else float(obs.get("best_bid", 0) or 0)
        ba = float(asks[0][0]) if asks else float(obs.get("best_ask", 0) or 0)
        if bb <= 0 or ba <= 0 or ba <= bb:
            bb = self._rp(mid - tick / 2.0)
            ba = self._rp(mid + tick / 2.0)
            if ba <= bb:
                ba = bb + tick
        spread_t = max(1, int(round((ba - bb) / tick)))

        # Short-horizon volatility of the mid
        dmid = 0.0 if self.prev_mid is None else mid - self.prev_mid
        if self.vol is None:
            self.vol = tick
        else:
            self.vol = 0.9 * self.vol + 0.1 * abs(dmid)
        v = max(self.vol, 0.5 * tick)

        # Quote-drift record (direction best quotes have been moving)
        if self.prev_bb is not None:
            q = self._sgn(bb - self.prev_bb) + self._sgn(ba - self.prev_ba)
            self.qhist.append(q)
            if len(self.qhist) > 6:
                self.qhist.pop(0)
        self.prev_mid, self.prev_bb, self.prev_ba = mid, bb, ba

        # Inventory bookkeeping
        lp = self.last_pos
        if pos != lp:
            self.since_change = 0
            if pos == 0:
                self.entry_price = None
            elif lp == 0 or self._sgn(pos) != self._sgn(lp) or self.entry_price is None:
                self.entry_price = mid
                self.entry_step = step
            elif abs(pos) > abs(lp):
                self.entry_price = (self.entry_price * abs(lp) + mid * (abs(pos) - abs(lp))) / abs(pos)
        else:
            self.since_change += 1
        self.last_pos = pos

        orders = []
        inv = pos / float(self.maxp)
        shock = abs(dmid) >= tick and abs(dmid) > 3.0 * v

        # Holding clock: shorter in volatile tape, longer when spread pays more
        max_hold = int(min(10, max(3, round(2.0 * spread_t * tick / v + 2))))

        # Exit logic: time, stop, or inventory too large
        if pos != 0 and self.entry_price is not None:
            s = self._sgn(pos)
            upnl = (mid - self.entry_price) * s
            age = step - self.entry_step
            stop = 2.0 * v + spread_t * tick
            if upnl < -stop or age >= max_hold or abs(pos) >= 0.8 * self.maxp:
                qty = min(abs(pos), self.maxq)
                orders.append({"side": "sell" if pos > 0 else "buy", "type": "market", "qty": int(qty)})
                return orders

        # Passive quote placement
        bid = bb
        ask = ba
        if spread_t >= 3:
            bid = bb + tick
            ask = ba - tick
        elif spread_t == 2:
            if pos > 0 or (pos == 0 and dmid > 0):
                ask = ba - tick
            else:
                bid = bb + tick

        skew_ticks = int(round(abs(inv) * 4))
        if pos > 0:
            bid -= skew_ticks * tick
        elif pos < 0:
            ask += skew_ticks * tick

        base = 6.0
        bid_scale = 1.0
        ask_scale = 1.0
        if shock:
            base = 3.0
            if dmid > 0:
                ask += tick
                ask_scale = 0.5
            else:
                bid -= tick
                bid_scale = 0.5

        bid = min(bid, ba - tick)
        ask = max(ask, bb + tick)
        if bid >= ask:
            bid = ask - tick
        bid = self._rp(bid)
        ask = self._rp(ask)

        bid_q = int(round(base * bid_scale * (1.0 - 1.5 * inv)))
        ask_q = int(round(base * ask_scale * (1.0 + 1.5 * inv)))
        bid_q = max(0, min(self.maxq, bid_q, self.maxp - pos))
        ask_q = max(0, min(self.maxq, ask_q, self.maxp + pos))

        # Idle fallback: small taker order following quote drift (or fading last move)
        if pos == 0 and self.since_change >= 4:
            qsum = sum(self.qhist)
            if qsum != 0:
                d = self._sgn(qsum)
            else:
                d = -self._sgn(dmid) if dmid != 0 else 0
            if d != 0:
                orders.append({"side": "buy" if d > 0 else "sell", "type": "market", "qty": 3})
                if d > 0:
                    bid_q = 0
                else:
                    ask_q = 0

        if bid_q > 0 and bid > 0:
            orders.append({"side": "buy", "type": "limit", "price": bid, "qty": bid_q})
        if ask_q > 0 and ask > 0:
            orders.append({"side": "sell", "type": "limit", "price": ask, "qty": ask_q})

        return orders[: self.maxo]
