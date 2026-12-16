# Strategy: Book-geometry trader that reads the price spacing of the visible limit-order ladder (how many ticks the 5 levels span on each side, ignoring queue sizes), leans toward the side whose ladder is sparse in price (less resistance to movement) over a ~7-step smoothed horizon, and works toward that target with skewed passive quotes plus market orders for large gaps or after brief idleness.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.ema_sig = 0.0
        self.raw_mean = 0.0
        self.raw_var = 1e-4
        self.n = 0
        self.last_pos = None
        self.idle = 0

    def _span(self, levels):
        # Price span of the visible ladder in ticks; missing levels count as sparse.
        if not levels:
            return 12.0
        prices = [float(p) for p, q in levels[:5]]
        if len(prices) == 1:
            span = 2.0
        else:
            span = abs(prices[-1] - prices[0]) / self.tick
        missing = 5 - len(prices)
        avg_gap = span / max(1, len(prices) - 1) if len(prices) > 1 else 2.0
        span += missing * max(2.0, avg_gap * 1.5)
        return max(span, 0.0)

    def _clip_qty(self, q, side, pos, pending_buy, pending_sell):
        q = int(max(0, min(self.max_qty, q)))
        if side == "buy":
            room = self.max_pos - pos - pending_buy
        else:
            room = self.max_pos + pos - pending_sell
        return int(max(0, min(q, room)))

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        pos = int(obs.get("position", 0))
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)
        mid = float(obs.get("mid", 0.0) or 0.0)

        if self.last_pos is None:
            self.last_pos = pos
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        if mid <= 0 or best_bid <= 0 or best_ask <= 0 or best_ask <= best_bid:
            return []

        spread_ticks = max(1.0, (best_ask - best_bid) / self.tick)

        # Raw geometry signal: sparse ask ladder -> upward bias; sparse bid ladder -> downward bias.
        ask_span = self._span(asks)
        bid_span = self._span(bids)
        raw = math.log(1.0 + ask_span) - math.log(1.0 + bid_span)

        # Normalize with slow running stats (de-mean persistent asymmetry).
        self.n += 1
        a_slow = 0.02 if self.n > 50 else 1.0 / self.n
        self.raw_mean += a_slow * (raw - self.raw_mean)
        dev = raw - self.raw_mean
        self.raw_var += a_slow * (dev * dev - self.raw_var)
        sd = math.sqrt(max(self.raw_var, 1e-8))
        z_inst = dev / (sd + 1e-6)
        z_inst = max(-4.0, min(4.0, z_inst))

        # ~7-step smoothing horizon.
        self.ema_sig += 0.25 * (z_inst - self.ema_sig)
        z = self.ema_sig

        # Target inventory, scaled down in wide-spread regimes.
        spread_scale = min(1.0, 2.5 / spread_ticks)
        target = int(round(self.max_pos * math.tanh(0.9 * z) * spread_scale))
        target = max(-self.max_pos, min(self.max_pos, target))
        gap = target - pos

        orders = []
        pend_buy = 0
        pend_sell = 0

        # Aggressive catch-up for large gaps, or forced small trade after idleness.
        mkt_qty = 0
        mkt_side = None
        if abs(gap) >= 20:
            mkt_side = "buy" if gap > 0 else "sell"
            mkt_qty = min(self.max_qty, max(3, abs(gap) // 3))
        elif self.idle >= 2:
            if gap != 0:
                mkt_side = "buy" if gap > 0 else "sell"
                mkt_qty = max(1, min(4, abs(gap)))
            else:
                d = 1 if z >= 0 else -1
                if abs(pos + d) > self.max_pos:
                    d = -d
                mkt_side = "buy" if d > 0 else "sell"
                mkt_qty = 1

        if mkt_side is not None and mkt_qty > 0:
            q = self._clip_qty(mkt_qty, mkt_side, pos, pend_buy, pend_sell)
            if q > 0:
                orders.append({"side": mkt_side, "type": "market", "qty": q})
                if mkt_side == "buy":
                    pend_buy += q
                else:
                    pend_sell += q

        # Passive skewed quotes at or inside the touch.
        if spread_ticks >= 3:
            bid_px = best_bid + self.tick
            ask_px = best_ask - self.tick
        else:
            bid_px = best_bid
            ask_px = best_ask
        # Lean the price toward the desired side when gap is meaningful.
        if gap > 8 and spread_ticks >= 2:
            bid_px = min(best_bid + self.tick, best_ask - self.tick)
        if gap < -8 and spread_ticks >= 2:
            ask_px = max(best_ask - self.tick, best_bid + self.tick)
        if ask_px <= bid_px:
            bid_px = best_bid
            ask_px = best_ask

        buy_q = int(round(3 + gap / 4.0))
        sell_q = int(round(3 - gap / 4.0))
        buy_q = max(1, min(self.max_qty, buy_q))
        sell_q = max(1, min(self.max_qty, sell_q))

        bq = self._clip_qty(buy_q, "buy", pos, pend_buy, pend_sell)
        if bq > 0 and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit",
                           "price": round(bid_px, 2), "qty": bq})
            pend_buy += bq
        sq = self._clip_qty(sell_q, "sell", pos, pend_buy, pend_sell)
        if sq > 0 and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit",
                           "price": round(ask_px, 2), "qty": sq})
            pend_sell += sq

        return orders
