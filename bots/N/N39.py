import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01) or 0.01)
        self.max_pos = int(params.get("max_position", 100) or 100)
        self.max_qty = int(params.get("max_order_qty", 10) or 10)
        self.max_orders = int(params.get("max_orders_per_tick", 10) or 10)

        self.last_mid = None
        self.var = None
        self.ema_fast = None
        self.ema_slow = None
        self.spread_ema = None

    # ------------------------------------------------------------------ utils
    def _num(self, x):
        try:
            v = float(x)
            if math.isfinite(v):
                return v
        except Exception:
            pass
        return None

    def _levels(self, side):
        out = []
        if not side:
            return out
        for lvl in side:
            try:
                p = float(lvl[0])
                q = float(lvl[1])
                if math.isfinite(p) and math.isfinite(q) and q > 0 and p > 0:
                    out.append((p, q))
            except Exception:
                continue
        return out

    def _to_ticks_floor(self, p):
        return int(math.floor(p / self.tick + 1e-7))

    def _to_ticks_ceil(self, p):
        return int(math.ceil(p / self.tick - 1e-7))

    def _px(self, t):
        return round(t * self.tick, 6)

    # --------------------------------------------------------------- main api
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        bids = self._levels(obs.get("bids"))
        asks = self._levels(obs.get("asks"))

        bb = self._num(obs.get("best_bid"))
        ba = self._num(obs.get("best_ask"))
        if bb is None and bids:
            bb = bids[0][0]
        if ba is None and asks:
            ba = asks[0][0]
        mid = self._num(obs.get("mid"))
        if bb is not None and ba is not None and ba > bb:
            mid = 0.5 * (bb + ba)
        if mid is None or mid <= 0:
            return []
        if bb is None or ba is None or ba <= bb:
            bb = mid - tick
            ba = mid + tick
        spread = max(ba - bb, tick)

        pos = int(obs.get("position", 0) or 0)

        # ---------------------------------------------------- volatility est
        if self.last_mid is None:
            self.last_mid = mid
            self.var = (spread * 0.5) ** 2
            self.ema_fast = mid
            self.ema_slow = mid
            self.spread_ema = spread
        d = mid - self.last_mid
        self.last_mid = mid
        self.var = 0.97 * self.var + 0.03 * d * d
        sigma = max(math.sqrt(max(self.var, 0.0)), 0.5 * tick)
        self.spread_ema = 0.95 * self.spread_ema + 0.05 * spread

        # ------------------------------------------------------- momentum
        self.ema_fast += 0.2 * (mid - self.ema_fast)
        self.ema_slow += 0.02 * (mid - self.ema_slow)
        mom = (self.ema_fast - self.ema_slow) / (sigma * 4.0 + 1e-12)
        mom = max(-1.0, min(1.0, mom))

        # -------------------------------------------------- book imbalance
        w = (1.0, 0.5, 0.25)
        bq = 0.0
        aq = 0.0
        for i in range(min(3, len(bids))):
            bq += w[i] * bids[i][1]
        for i in range(min(3, len(asks))):
            aq += w[i] * asks[i][1]
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        b1 = bids[0][1] if bids else 1.0
        a1 = asks[0][1] if asks else 1.0
        micro = (ba * b1 + bb * a1) / (b1 + a1) if (b1 + a1) > 0 else mid

        # ------------------------------------------------------ trade flow
        flow = 0.0
        vols = obs.get("trade_volumes") or []
        try:
            recent = [float(v) for v in list(vols)[-20:]]
            if recent:
                n = len(recent)
                wts = np.linspace(0.3, 1.0, n)
                arr = np.array(recent, dtype=float)
                arr = np.where(np.isfinite(arr), arr, 0.0)
                tot = float(np.sum(np.abs(arr) * wts))
                if tot > 0:
                    flow = float(np.sum(arr * wts)) / tot
        except Exception:
            flow = 0.0

        # ---------------------------------------------------- fair value
        alpha = (
            0.6 * (micro - mid)
            + 0.15 * imb * spread
            + 0.20 * flow * spread
            + 0.25 * mom * sigma
        )
        fair = mid + alpha

        inv = pos / float(self.max_pos)
        skew_unit = max(spread, 2.0 * sigma)
        reservation = fair - inv * skew_unit * 1.2

        half = max(tick, 0.4 * spread, 0.6 * sigma)

        bid_t = self._to_ticks_floor(reservation - half)
        ask_t = self._to_ticks_ceil(reservation + half)

        bb_t = int(round(bb / tick))
        ba_t = int(round(ba / tick))

        # stay passive (never cross the book with limit quotes)
        bid_t = min(bid_t, ba_t - 1)
        ask_t = max(ask_t, bb_t + 1)
        # don't step too far ahead of the touch when the spread is wide
        if ba_t - bb_t >= 3:
            bid_t = min(bid_t, bb_t + 1 + max(0, int(alpha > 0)))
            ask_t = max(ask_t, ba_t - 1 - max(0, int(alpha < 0)))
            bid_t = min(bid_t, ba_t - 1)
            ask_t = max(ask_t, bb_t + 1)
        if ask_t <= bid_t:
            ask_t = bid_t + 1

        # don't sit far from the touch uselessly; cap depth
        bid_t = max(bid_t, bb_t - 6)
        ask_t = min(ask_t, ba_t + 6)

        orders = []

        # ------------------------------------------ emergency inventory cut
        strong = 0.5 * spread
        if pos >= int(0.9 * self.max_pos) and alpha < -strong * 0.5:
            q = min(self.max_qty, max(1, pos - int(0.6 * self.max_pos)))
            orders.append({"side": "sell", "type": "market", "qty": int(q)})
        elif pos <= -int(0.9 * self.max_pos) and alpha > strong * 0.5:
            q = min(self.max_qty, max(1, -pos - int(0.6 * self.max_pos)))
            orders.append({"side": "buy", "type": "market", "qty": int(q)})

        mkt_sell = sum(o["qty"] for o in orders if o["side"] == "sell")
        mkt_buy = sum(o["qty"] for o in orders if o["side"] == "buy")

        buy_cap = max(0, self.max_pos - pos - mkt_buy)
        sell_cap = max(0, self.max_pos + pos - mkt_sell)

        # size scaling based on inventory
        buy_scale = max(0.0, 1.0 - max(0.0, inv) * 1.1)
        sell_scale = max(0.0, 1.0 - max(0.0, -inv) * 1.1)
        # lean against adverse signals on top level
        if alpha > 0.3 * spread:
            sell_scale *= 0.5
        elif alpha < -0.3 * spread:
            buy_scale *= 0.5

        step_t = max(1, int(round(sigma / tick)))
        level_mult = (1.0, 0.8, 0.6)
        n_levels = 3

        remaining_slots = self.max_orders - len(orders)
        per_side = max(0, min(n_levels, remaining_slots // 2))

        buys = []
        sells = []
        for i in range(per_side):
            # bids
            qb = int(round(self.max_qty * buy_scale * level_mult[i]))
            qb = min(qb, self.max_qty, buy_cap)
            if qb > 0:
                p_t = bid_t - i * step_t
                if p_t > 0:
                    buys.append({"side": "buy", "type": "limit",
                                 "price": self._px(p_t), "qty": int(qb)})
                    buy_cap -= qb
            # asks
            qs = int(round(self.max_qty * sell_scale * level_mult[i]))
            qs = min(qs, self.max_qty, sell_cap)
            if qs > 0:
                p_t = ask_t + i * step_t
                sells.append({"side": "sell", "type": "limit",
                              "price": self._px(p_t), "qty": int(qs)})
                sell_cap -= qs

        # ensure at least a small reducing quote when heavily positioned
        if pos > 0 and not sells and sell_cap > 0:
            sells.append({"side": "sell", "type": "limit",
                          "price": self._px(max(ask_t, bb_t + 1)),
                          "qty": int(min(self.max_qty, sell_cap))})
        if pos < 0 and not buys and buy_cap > 0:
            p_t = min(bid_t, ba_t - 1)
            if p_t > 0:
                buys.append({"side": "buy", "type": "limit",
                             "price": self._px(p_t),
                             "qty": int(min(self.max_qty, buy_cap))})

        # interleave so top-of-book orders survive any truncation
        merged = []
        for i in range(max(len(buys), len(sells))):
            if i < len(buys):
                merged.append(buys[i])
            if i < len(sells):
                merged.append(sells[i])

        orders.extend(merged)
        return orders[: self.max_orders]
