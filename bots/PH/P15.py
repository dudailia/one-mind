import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.loss_limit = 150.0      # daily loss limit in cash units
        self.alpha = 0.2             # smoothing for queue-refresh estimates
        self.window = 20             # queue-size history length
        self.enter_thr = 0.25        # minimum score to join a queue
        self.gone_frac = 0.4         # queue considered gone below this share of its average

        self.prev_bid = None
        self.prev_ask = None
        self.prev_bq = 0
        self.prev_aq = 0
        self.bid_refresh = 0.0
        self.ask_refresh = 0.0
        self.bq_hist = []
        self.aq_hist = []
        self.start_equity = None
        self.halted = False

    def _px(self, x):
        return round(round(x / self.tick) * self.tick, 2)

    def _gone(self, q, hist):
        if len(hist) < 5:
            return False
        m = sum(hist) / len(hist)
        return m > 0 and q < self.gone_frac * m

    def _push(self, hist, v):
        hist.append(v)
        if len(hist) > self.window:
            del hist[0]

    def on_tick(self, obs: dict) -> list[dict]:
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        if not bids or not asks:
            return []

        bb, bq = float(bids[0][0]), int(bids[0][1])
        ba, aq = float(asks[0][0]), int(asks[0][1])
        pos = int(obs["position"])
        equity = float(obs["cash"]) + pos * float(obs["mid"])

        if self.start_equity is None:
            self.start_equity = equity
        if equity - self.start_equity <= -self.loss_limit:
            self.halted = True

        # Track how the queue at the best price refreshes or thins.
        a = self.alpha
        if self.prev_bid is not None and bb == self.prev_bid:
            inc = bq - self.prev_bq
            if inc > 0:
                self.bid_refresh = (1 - a) * self.bid_refresh + a * inc
            else:
                self.bid_refresh *= (1 - a)
        else:
            self.bid_refresh *= 0.5

        if self.prev_ask is not None and ba == self.prev_ask:
            inc = aq - self.prev_aq
            if inc > 0:
                self.ask_refresh = (1 - a) * self.ask_refresh + a * inc
            else:
                self.ask_refresh *= (1 - a)
        else:
            self.ask_refresh *= 0.5

        bid_gone = self._gone(bq, self.bq_hist)
        ask_gone = self._gone(aq, self.aq_hist)
        self._push(self.bq_hist, bq)
        self._push(self.aq_hist, aq)

        self.prev_bid, self.prev_bq = bb, bq
        self.prev_ask, self.prev_aq = ba, aq

        # Queue-based score: refresh flow plus top-of-book size imbalance.
        total = self.bid_refresh + self.ask_refresh + 1e-9
        flow = (self.bid_refresh - self.ask_refresh) / total
        imb = (bq - aq) / float(bq + aq) if (bq + aq) > 0 else 0.0
        score = 0.5 * flow + 0.5 * imb

        orders = []

        # Halted by daily loss limit: flatten and stop quoting.
        if self.halted:
            if pos > 0:
                orders.append({"side": "sell", "type": "market", "qty": min(pos, self.max_q)})
            elif pos < 0:
                orders.append({"side": "buy", "type": "market", "qty": min(-pos, self.max_q)})
            return orders[: self.max_orders]

        # Step away: if the queue we depend on vanishes, exit inventory and do not quote that side.
        exit_bid_side = False
        exit_ask_side = False
        if pos > 0 and bid_gone:
            orders.append({"side": "sell", "type": "market", "qty": min(pos, self.max_q)})
            exit_bid_side = True
        if pos < 0 and ask_gone:
            orders.append({"side": "buy", "type": "market", "qty": min(-pos, self.max_q)})
            exit_ask_side = True

        strength = min(1.0, abs(score) / 0.6)
        base_q = max(1, int(round(self.max_q * strength)))

        # Join the bid where size keeps refreshing at the best price.
        if (not bid_gone and not exit_bid_side and not exit_ask_side
                and score > self.enter_thr and pos < self.max_pos):
            room = self.max_pos - pos
            q = min(base_q, room, self.max_q)
            if q > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._px(bb), "qty": int(q)})

        # Join the ask on the mirror condition.
        if (not ask_gone and not exit_ask_side and not exit_bid_side
                and score < -self.enter_thr and pos > -self.max_pos):
            room = self.max_pos + pos
            q = min(base_q, room, self.max_q)
            if q > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._px(ba), "qty": int(q)})

        return orders[: self.max_orders]
