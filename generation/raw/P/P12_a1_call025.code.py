import math
import numpy as np


class Strategy:
    """
    Lagos 2007 broker: in a thin book, whoever shows size moves the price.
    So we never show size when buying. We sit quietly under the market when
    sellers are dumping, take the stock off their hands a few shares at a time,
    let the crowd push it up, then feed our inventory into their excitement.
    The patient buyer eats first.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.fast = None
        self.slow = None
        self.var = None
        self.last_mid = None

        self.last_pos = 0
        self.last_cash = None
        self.avg_cost = 0.0

        self.peak_since_entry = None
        self.cooldown = 0

    # ------------------------------------------------------------------ utils
    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _clip_qty(self, q):
        return int(max(0, min(self.max_qty, q)))

    def _update_cost(self, pos, cash):
        if self.last_cash is None:
            self.last_cash = cash
            self.last_pos = pos
            return
        dpos = pos - self.last_pos
        dcash = cash - self.last_cash
        if dpos != 0:
            fill_px = -dcash / dpos if dpos != 0 else 0.0
            if fill_px <= 0 or not math.isfinite(fill_px):
                fill_px = self.last_mid if self.last_mid else 0.0
            if self.last_pos >= 0 and pos > self.last_pos:
                # adding to long
                tot = self.last_pos * self.avg_cost + dpos * fill_px
                self.avg_cost = tot / pos if pos != 0 else 0.0
            elif pos <= 0:
                self.avg_cost = 0.0 if pos == 0 else fill_px
            # reducing long keeps avg cost
        self.last_pos = pos
        self.last_cash = cash

    # ------------------------------------------------------------------ main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []

        if not (mid and math.isfinite(mid)) or mid <= 0:
            return []
        if bb is None or not math.isfinite(bb) or bb <= 0:
            bb = mid - self.tick
        if ba is None or not math.isfinite(ba) or ba <= 0:
            ba = mid + self.tick
        bb, ba = float(bb), float(ba)

        self._update_cost(pos, cash)

        # ---- read the tape
        if self.fast is None:
            self.fast = self.slow = mid
            self.var = (0.002 * mid) ** 2
            self.last_mid = mid
        ret = mid - self.last_mid
        self.var = 0.97 * self.var + 0.03 * ret * ret
        self.fast = 0.75 * self.fast + 0.25 * mid
        self.slow = 0.97 * self.slow + 0.03 * mid
        self.last_mid = mid
        vol = max(math.sqrt(self.var), self.tick)

        # how far are we from "fair" in units of noise
        dev = (mid - self.slow) / (vol * 4.0)

        # who has been showing size recently
        n = min(len(tv), 20)
        if n > 0:
            recent = np.array(tv[-n:], dtype=float)
            gross = np.sum(np.abs(recent))
            flow = float(np.sum(recent) / gross) if gross > 0 else 0.0
            n5 = min(len(tv), 5)
            hot = np.array(tv[-n5:], dtype=float)
            hg = np.sum(np.abs(hot))
            hot_flow = float(np.sum(hot) / hg) if hg > 0 else 0.0
        else:
            flow = hot_flow = 0.0

        momentum = (self.fast - self.slow) / (vol * 4.0)

        bid_depth = sum(q for _, q in bids[:3]) if bids else 0
        ask_depth = sum(q for _, q in asks[:3]) if asks else 0
        imb = (bid_depth - ask_depth) / (bid_depth + ask_depth) if (bid_depth + ask_depth) > 0 else 0.0

        weakness = (-dev) * 0.6 + (-flow) * 0.6 + (-hot_flow) * 0.3
        excitement = dev * 0.6 + flow * 0.5 + hot_flow * 0.4 + momentum * 0.3 + imb * 0.2

        orders = []
        room = self.max_pos - pos

        # ---- risk: if the boom has turned and we're bleeding, get out
        if pos > 0:
            if self.peak_since_entry is None:
                self.peak_since_entry = mid
            self.peak_since_entry = max(self.peak_since_entry, mid)
        else:
            self.peak_since_entry = None

        if self.cooldown > 0:
            self.cooldown -= 1

        if pos > 0 and self.avg_cost > 0:
            loss_frac = (self.avg_cost - mid) / self.avg_cost
            trend_broken = momentum < -1.2 and flow < -0.4
            if loss_frac > 0.06 or (loss_frac > 0.03 and trend_broken):
                q = self._clip_qty(min(pos, self.max_qty))
                if q > 0:
                    orders.append({"side": "sell", "type": "market", "qty": q})
                if pos - q > 0:
                    q2 = self._clip_qty(min(pos - q, self.max_qty))
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._rt(bb), "qty": q2})
                self.cooldown = 15
                return orders

        # never short: the boom is for owning, not betting against
        if pos < 0:
            q = self._clip_qty(-pos)
            orders.append({"side": "buy", "type": "market", "qty": q})
            return orders

        # ---- SELL INTO THE EXCITEMENT
        if pos > 0:
            in_profit = self.avg_cost <= 0 or mid > self.avg_cost + 2 * self.tick
            if excitement > 1.2 and in_profit:
                # crowd is chasing: feed them, layered up the book
                chunk = max(3, int(pos * min(0.6, 0.2 + 0.15 * excitement)))
                levels = [ba, ba + self.tick, ba + 2 * self.tick, ba + 4 * self.tick]
                left = min(pos, chunk)
                for px in levels:
                    if left <= 0 or len(orders) >= self.max_orders - 2:
                        break
                    q = self._clip_qty(min(left, max(2, self.max_qty // 2)))
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._rt(px), "qty": q})
                    left -= q
                if hot_flow < 0.0 and dev > 1.5 and left > 0:
                    # excitement cresting: hit the bid with a slice
                    q = self._clip_qty(min(left, 4))
                    if q > 0:
                        orders.append({"side": "sell", "type": "limit",
                                       "price": self._rt(bb), "qty": q})
            elif excitement > 0.5 and in_profit:
                # warm market: offer above, let buyers come up to us
                q = self._clip_qty(max(2, pos // 4))
                px = max(ba, self._rt(self.avg_cost + 3 * self.tick)) if self.avg_cost > 0 else ba
                orders.append({"side": "sell", "type": "limit",
                               "price": self._rt(px + self.tick), "qty": q})
            elif self.peak_since_entry is not None and self.avg_cost > 0:
                # trailing take: gave back a lot from the top while still green
                gave_back = self.peak_since_entry - mid
                if mid > self.avg_cost and gave_back > 6 * vol and momentum < -0.5:
                    q = self._clip_qty(max(2, pos // 3))
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._rt(ba), "qty": q})
                else:
                    # standing offer far above to catch spikes
                    q = self._clip_qty(max(1, pos // 6))
                    px = max(ba + 3 * self.tick, mid + 5 * vol)
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._rt(px), "qty": q})

        # ---- BUY QUIETLY INTO WEAKNESS
        selling_now = any(o["side"] == "sell" for o in orders)
        if room > 0 and self.cooldown == 0 and not (selling_now and excitement > 0.5):
            if weakness > 0.6:
                # sellers are dumping: sit under them in small lots, never show size
                budget = min(room, int(6 + 8 * min(weakness, 2.0)))
                levels = [bb, bb - self.tick, bb - 2 * self.tick, bb - 4 * self.tick]
                lot = max(1, self.max_qty // 3)
                for px in levels:
                    if budget <= 0 or len(orders) >= self.max_orders:
                        break
                    q = self._clip_qty(min(lot, budget))
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._rt(px), "qty": q})
                    budget -= q
                # capitulation: a big seller just walked in and the book is thin
                if weakness > 1.6 and hot_flow < -0.6 and self.spread_ok(bb, ba, vol) \
                        and len(orders) < self.max_orders and budget > 0:
                    q = self._clip_qty(min(3, budget))
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._rt(ba), "qty": q})
            elif weakness > 0.2 and excitement < 0.5:
                # mild softness: one quiet bid a tick under the best
                q = self._clip_qty(min(room, 3))
                if q > 0 and len(orders) < self.max_orders:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._rt(bb - self.tick), "qty": q})
            elif pos == 0 and momentum > 0.3 and dev < 0.8 and flow > 0:
                # boom is on but we're flat: get a small seat at the bid
                q = self._clip_qty(min(room, 2))
                if q > 0 and len(orders) < self.max_orders:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._rt(bb), "qty": q})

        return orders[: self.max_orders]

    def spread_ok(self, bb, ba, vol):
        return (ba - bb) <= max(3 * self.tick, 2 * vol)
