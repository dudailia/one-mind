import math
import numpy as np


class Strategy:
    """
    Co-located book-imbalance scalper.
    Read the top of the book. When one side is thin and the other is heavy,
    take the thin side before price moves through it. Exit within a few
    heartbeats, whether the trade worked or not.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Signal construction
        self.level_weights = [1.0, 0.6, 0.35, 0.2, 0.1]
        self.flow_window = 12
        self.book_w = 0.65
        self.top_w = 0.20
        self.flow_w = 0.15

        # Entry / exit thresholds
        self.entry_thresh = 0.38
        self.thin_ratio = 0.45        # thin side top qty / heavy side top qty
        self.max_spread_ticks = 2.5
        self.trade_cap = 30           # moderate size per trade
        self.max_hold = 3             # steps: "longer than a heartbeat, something went wrong"
        self.stop_ticks = 2.0
        self.take_ticks = 1.5
        self.flip_thresh = 0.10

        # State
        self.entry_step = None
        self.entry_price = None
        self.entry_side = 0
        self.last_pos = 0
        self.cooldown_until = -1

    # ---------- helpers ----------
    def _book_imbalance(self, bids, asks):
        bw = 0.0
        aw = 0.0
        n = min(len(self.level_weights), max(len(bids), len(asks)))
        for i in range(n):
            w = self.level_weights[i]
            if i < len(bids):
                bw += w * float(bids[i][1])
            if i < len(asks):
                aw += w * float(asks[i][1])
        tot = bw + aw
        if tot <= 0:
            return 0.0
        return (bw - aw) / tot

    def _top_imbalance(self, bids, asks):
        bq = float(bids[0][1]) if bids else 0.0
        aq = float(asks[0][1]) if asks else 0.0
        tot = bq + aq
        if tot <= 0:
            return 0.0, bq, aq
        return (bq - aq) / tot, bq, aq

    def _flow(self, vols):
        if not vols:
            return 0.0
        recent = vols[-self.flow_window:]
        tot = 0.0
        absum = 0.0
        n = len(recent)
        for i, v in enumerate(recent):
            w = 0.5 + 0.5 * (i + 1) / n   # newer prints count more
            tot += w * float(v)
            absum += w * abs(float(v))
        if absum <= 0:
            return 0.0
        return tot / absum

    def _chunks(self, side, qty, otype="market", price=None, max_n=None):
        orders = []
        if max_n is None:
            max_n = self.max_orders
        remaining = int(qty)
        while remaining > 0 and len(orders) < max_n:
            q = min(self.max_qty, remaining)
            o = {"side": side, "type": otype, "qty": int(q)}
            if otype == "limit":
                o["price"] = round(float(price), 2)
            orders.append(o)
            remaining -= q
        return orders

    def _flatten(self, pos):
        if pos > 0:
            return self._chunks("sell", pos)
        if pos < 0:
            return self._chunks("buy", -pos)
        return []

    def _reset(self):
        self.entry_step = None
        self.entry_price = None
        self.entry_side = 0

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            step = int(obs.get("step", 0))
            pos = int(obs.get("position", 0))
            bids = obs.get("bids") or []
            asks = obs.get("asks") or []

            # Track entries/exits from fills
            if pos == 0:
                if self.last_pos != 0:
                    self.cooldown_until = step  # no real cooldown, just reset
                self._reset()
            elif self.last_pos == 0 or (pos > 0) != (self.last_pos > 0):
                # fresh position opened (or flipped)
                self.entry_step = step - 1
                self.entry_side = 1 if pos > 0 else -1
                mid0 = obs.get("mid")
                if self.entry_side > 0 and asks:
                    self.entry_price = float(asks[0][0]) if mid0 is None else float(mid0)
                elif self.entry_side < 0 and bids:
                    self.entry_price = float(bids[0][0]) if mid0 is None else float(mid0)
                else:
                    self.entry_price = float(mid0) if mid0 is not None else None
            self.last_pos = pos

            if not bids or not asks:
                # Blind book: get out, don't guess.
                return self._flatten(pos)

            best_bid = float(bids[0][0])
            best_ask = float(asks[0][0])
            mid = 0.5 * (best_bid + best_ask)
            spread = best_ask - best_bid
            spread_ticks = spread / self.tick if self.tick > 0 else 0.0

            book_imb = self._book_imbalance(bids, asks)
            top_imb, bq, aq = self._top_imbalance(bids, asks)
            flow = self._flow(obs.get("trade_volumes") or [])
            signal = self.book_w * book_imb + self.top_w * top_imb + self.flow_w * flow

            # ----- Manage open position: short leash -----
            if pos != 0:
                side = 1 if pos > 0 else -1
                held = step - (self.entry_step if self.entry_step is not None else step)
                pnl_ticks = 0.0
                if self.entry_price is not None and self.tick > 0:
                    pnl_ticks = side * (mid - self.entry_price) / self.tick

                exit_now = False
                if held >= self.max_hold:
                    exit_now = True                      # held too long
                elif pnl_ticks <= -self.stop_ticks:
                    exit_now = True                      # wrong, cut it
                elif side * signal < -self.flip_thresh:
                    exit_now = True                      # book flipped on us
                elif pnl_ticks >= self.take_ticks and side * signal < self.entry_thresh:
                    exit_now = True                      # got the move, pressure fading

                if exit_now:
                    return self._flatten(pos)

                # Still in, pressure still with us: optionally add while imbalance strong
                if side * signal >= self.entry_thresh and abs(pos) < self.trade_cap and held <= 1:
                    room = min(self.trade_cap - abs(pos), self.max_pos - abs(pos))
                    if side > 0 and aq > 0:
                        q = int(min(room, aq))
                        return self._chunks("buy", q, "limit", best_ask, max_n=3)
                    if side < 0 and bq > 0:
                        q = int(min(room, bq))
                        return self._chunks("sell", q, "limit", best_bid, max_n=3)
                return []

            # ----- Flat: look for thin vs heavy -----
            if spread_ticks > self.max_spread_ticks or spread <= 0:
                return []

            orders = []
            if signal >= self.entry_thresh:
                # Bids heavy, asks thin -> lift the thin offer
                heavy = bq if bq > 0 else 1.0
                if aq > 0 and aq / heavy <= self.thin_ratio:
                    q = int(min(self.trade_cap, self.max_pos, aq + (float(asks[1][1]) if len(asks) > 1 and spread_ticks <= 1.5 and signal > 0.6 else 0)))
                    price = best_ask if q <= aq else (float(asks[1][0]) if len(asks) > 1 else best_ask)
                    orders = self._chunks("buy", q, "limit", price, max_n=3)
            elif signal <= -self.entry_thresh:
                # Asks heavy, bids thin -> hit the thin bid
                heavy = aq if aq > 0 else 1.0
                if bq > 0 and bq / heavy <= self.thin_ratio:
                    q = int(min(self.trade_cap, self.max_pos, bq + (float(bids[1][1]) if len(bids) > 1 and spread_ticks <= 1.5 and signal < -0.6 else 0)))
                    price = best_bid if q <= bq else (float(bids[1][0]) if len(bids) > 1 else best_bid)
                    orders = self._chunks("sell", q, "limit", price, max_n=3)

            return orders
        except Exception:
            # Never die on the rack: flatten if we can, else sit out.
            try:
                p = int(obs.get("position", 0))
                return self._flatten(p)
            except Exception:
                return []
