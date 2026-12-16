import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = params.get("tick_size", 0.01)
        self.max_pos = params.get("max_position", 100)
        self.max_qty = params.get("max_order_qty", 10)
        self.max_orders = params.get("max_orders_per_tick", 10)
        self.start_cash = None
        self.start_equity = None
        self.halted = False
        self.loss_limit = 60.0  # strict daily loss limit in currency units
        self.prev_bid = None
        self.prev_ask = None
        self.prev_bq = None
        self.prev_aq = None
        self.refresh_bid = 0.0  # EMA of bid-side size persistence
        self.refresh_ask = 0.0
        self.cooldown = 0
        self.last_step = -1

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._act(obs)
        except Exception:
            return []

    def _act(self, obs):
        orders = []
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))
        mid = obs.get("mid")
        if not bids or not asks or mid is None:
            return []
        bb, bq = bids[0]
        ba, aq = asks[0]
        spread = ba - bb

        equity = obs["cash"] + pos * mid
        if self.start_equity is None:
            self.start_equity = equity
        pnl = equity - self.start_equity

        # strict daily loss limit: flatten and stop
        if pnl < -self.loss_limit:
            self.halted = True
        if self.halted:
            return self._flatten(pos)

        # queue refresh tracking: did size at best hold or get replenished?
        if self.prev_bid is not None:
            if bb == self.prev_bid:
                held = 1.0 if bq >= 0.8 * self.prev_bq else 0.0
            else:
                held = 1.0 if bb > self.prev_bid else 0.0
            self.refresh_bid = 0.8 * self.refresh_bid + 0.2 * held
            if ba == self.prev_ask:
                held = 1.0 if aq >= 0.8 * self.prev_aq else 0.0
            else:
                held = 1.0 if ba < self.prev_ask else 0.0
            self.refresh_ask = 0.8 * self.refresh_ask + 0.2 * held
        self.prev_bid, self.prev_ask = bb, ba
        self.prev_bq, self.prev_aq = bq, aq

        # depth imbalance over top levels
        db = sum(q for _, q in bids[:3])
        da = sum(q for _, q in asks[:3])
        imb = (db - da) / (db + da) if (db + da) > 0 else 0.0
        top_imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0
        signal = 0.6 * imb + 0.4 * top_imb

        # recent trade flow
        tv = obs.get("trade_volumes") or []
        flow = 0.0
        if tv:
            recent = tv[-10:]
            tot = sum(abs(v) for v in recent)
            if tot > 0:
                flow = sum(recent) / tot

        # microprice lean
        micro = (bb * aq + ba * bq) / (bq + aq) if (bq + aq) > 0 else mid
        lean = (micro - mid) / self.tick

        # step away when queue disappears: thin book on both sides
        thin = (bq + aq) < 4
        if thin:
            # only reduce risk
            return self._reduce(pos, bb, ba)

        # inventory skew
        inv = pos / float(self.max_pos)
        size = max(1, min(self.max_qty, 5))

        # decide which sides to join
        bid_ok = self.refresh_bid > 0.4 and signal > -0.5
        ask_ok = self.refresh_ask > 0.4 and signal < 0.5

        # directional tilt from signal, flow, lean
        tilt = signal + 0.3 * flow + 0.3 * lean
        if tilt > 0.25:
            ask_ok = ask_ok and (tilt < 0.6 and pos > 0)
        elif tilt < -0.25:
            bid_ok = bid_ok and (tilt > -0.6 and pos < 0)

        # inventory limits: stop adding near limit
        if pos >= 0.8 * self.max_pos:
            bid_ok = False
        if pos <= -0.8 * self.max_pos:
            ask_ok = False

        # quote at best price, joining the queue; need spread >= 2 ticks to improve safely
        bid_px = bb
        ask_px = ba
        if spread >= 3 * self.tick - 1e-9:
            if tilt > 0.25:
                bid_px = bb + self.tick
            elif tilt < -0.25:
                ask_px = ba - self.tick

        # skew quantities by inventory
        bq_size = int(max(1, round(size * (1 - inv))))
        aq_size = int(max(1, round(size * (1 + inv))))
        bq_size = min(bq_size, self.max_qty)
        aq_size = min(aq_size, self.max_qty)

        if bid_ok and bid_px < ask_px:
            orders.append({"side": "buy", "type": "limit",
                           "price": self._round(bid_px), "qty": bq_size})
        if ask_ok and ask_px > bid_px:
            orders.append({"side": "sell", "type": "limit",
                           "price": self._round(ask_px), "qty": aq_size})

        # lean out of inventory when it is large and signal turns against us
        if pos > 40 and tilt < -0.3:
            orders.append({"side": "sell", "type": "limit",
                           "price": self._round(bb), "qty": min(self.max_qty, 5)})
        elif pos < -40 and tilt > 0.3:
            orders.append({"side": "buy", "type": "limit",
                           "price": self._round(ba), "qty": min(self.max_qty, 5)})

        return orders[: self.max_orders]

    def _reduce(self, pos, bb, ba):
        out = []
        q = min(self.max_qty, abs(pos))
        if pos > 0 and q > 0:
            out.append({"side": "sell", "type": "limit",
                        "price": self._round(ba), "qty": q})
        elif pos < 0 and q > 0:
            out.append({"side": "buy", "type": "limit",
                        "price": self._round(bb), "qty": q})
        return out

    def _flatten(self, pos):
        if pos == 0:
            return []
        q = min(self.max_qty, abs(pos))
        side = "sell" if pos > 0 else "buy"
        return [{"side": side, "type": "market", "qty": q}]
