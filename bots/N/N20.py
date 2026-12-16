import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.decimals = max(0, int(round(-math.log10(self.tick))))

        self.prev_mid = None
        self.vol = None          # EWMA of absolute mid changes
        self.ema_fast = None
        self.ema_slow = None
        self.last_mid = None

    # ------------------------------------------------------------------ utils
    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, self.decimals)

    def _floor_tick(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, self.decimals)

    def _ceil_tick(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, self.decimals)

    @staticmethod
    def _ok(x):
        try:
            return x is not None and math.isfinite(float(x))
        except Exception:
            return False

    # ------------------------------------------------------------------- main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0) or 0)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._ok(bb) and bids:
            bb = bids[0][0]
        if not self._ok(ba) and asks:
            ba = asks[0][0]
        if not (self._ok(bb) and self._ok(ba)):
            return []
        bb = float(bb)
        ba = float(ba)
        if ba <= bb:
            return []
        mid = 0.5 * (bb + ba)
        spread = ba - bb

        # ---------------------------------------------------- state updates
        if self.prev_mid is None:
            self.prev_mid = mid
            self.vol = 2.0 * tick
            self.ema_fast = mid
            self.ema_slow = mid
        dm = abs(mid - self.prev_mid)
        self.vol = 0.95 * self.vol + 0.05 * dm
        self.vol = max(self.vol, 0.5 * tick)
        self.ema_fast += 0.2 * (mid - self.ema_fast)
        self.ema_slow += 0.03 * (mid - self.ema_slow)
        self.prev_mid = mid

        # ---------------------------------------------------- book signals
        bq1 = float(bids[0][1]) if bids else 1.0
        aq1 = float(asks[0][1]) if asks else 1.0
        bq1 = max(bq1, 1e-9)
        aq1 = max(aq1, 1e-9)
        micro = (bb * aq1 + ba * bq1) / (bq1 + aq1)

        bsum = 0.0
        asum = 0.0
        for i, lvl in enumerate(bids[:5]):
            bsum += float(lvl[1]) * (0.6 ** i)
        for i, lvl in enumerate(asks[:5]):
            asum += float(lvl[1]) * (0.6 ** i)
        imb = (bsum - asum) / (bsum + asum) if (bsum + asum) > 0 else 0.0

        # ---------------------------------------------------- trade flow
        vols = obs.get("trade_volumes") or []
        flow = 0.0
        if len(vols) > 0:
            v = np.asarray(vols, dtype=float)
            n = v.shape[0]
            w = 0.85 ** np.arange(n - 1, -1, -1, dtype=float)
            denom = float(np.sum(w * np.abs(v)))
            if denom > 0:
                flow = float(np.sum(w * v)) / denom

        # ---------------------------------------------------- trend
        trend = (self.ema_fast - self.ema_slow) / max(self.vol, tick)
        trend = max(-3.0, min(3.0, trend))

        # ---------------------------------------------------- fair value
        half_sp = max(0.5 * spread, 0.5 * tick)
        alpha = (micro - mid) \
            + 0.25 * imb * half_sp \
            + 0.30 * flow * half_sp \
            + 0.10 * trend * self.vol
        # cap alpha so we never trust the signal too much
        cap = half_sp + 2.0 * self.vol
        alpha = max(-cap, min(cap, alpha))
        fair = mid + alpha

        # inventory skew
        inv = pos / float(self.max_pos)
        skew = inv * (half_sp + 2.0 * self.vol) * 1.2
        res = fair - skew

        # ---------------------------------------------------- quote prices
        # base: join touch, improve by one tick if spread is wide
        n_spread_ticks = int(round(spread / tick))
        if n_spread_ticks >= 3:
            base_bid = bb + tick
            base_ask = ba - tick
        else:
            base_bid = bb
            base_ask = ba

        shift = res - mid
        bid_px = self._floor_tick(base_bid + shift)
        ask_px = self._ceil_tick(base_ask + shift)

        # stay passive
        bid_px = min(bid_px, self._rp(ba - tick))
        ask_px = max(ask_px, self._rp(bb + tick))
        # never quote through our own reservation price in a losing way
        bid_px = min(bid_px, self._floor_tick(res - 0.25 * tick))
        ask_px = max(ask_px, self._ceil_tick(res + 0.25 * tick))
        if bid_px >= ask_px:
            bid_px = self._rp(ask_px - tick)

        orders = []
        buy_cap = self.max_pos - pos
        sell_cap = self.max_pos + pos

        # ---------------------------------------------------- inventory emergency
        hard = int(0.85 * self.max_pos)
        if pos > hard and len(orders) < self.max_orders:
            q = min(self.max_qty, pos - int(0.6 * self.max_pos), sell_cap)
            if q > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._rp(bb), "qty": int(q)})
                sell_cap -= q
        elif pos < -hard and len(orders) < self.max_orders:
            q = min(self.max_qty, -pos - int(0.6 * self.max_pos), buy_cap)
            if q > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._rp(ba), "qty": int(q)})
                buy_cap -= q

        # ---------------------------------------------------- opportunistic take
        take_edge = 0.75 * spread + tick
        if fair - ba > take_edge and pos < 0.5 * self.max_pos and buy_cap > 0:
            q = min(self.max_qty // 2 or 1, buy_cap, int(aq1) if aq1 >= 1 else 1)
            if q > 0 and len(orders) < self.max_orders:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._rp(ba), "qty": int(q)})
                buy_cap -= q
        elif bb - fair > take_edge and pos > -0.5 * self.max_pos and sell_cap > 0:
            q = min(self.max_qty // 2 or 1, sell_cap, int(bq1) if bq1 >= 1 else 1)
            if q > 0 and len(orders) < self.max_orders:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._rp(bb), "qty": int(q)})
                sell_cap -= q

        # ---------------------------------------------------- passive ladder
        # size shrinks on the side that adds to inventory
        long_frac = max(0.0, inv)
        short_frac = max(0.0, -inv)
        bid_base_q = max(1, int(round(self.max_qty * (1.0 - long_frac))))
        ask_base_q = max(1, int(round(self.max_qty * (1.0 - short_frac))))

        level_gap = max(1, int(round(self.vol / tick)))
        n_levels = 3
        for lvl in range(n_levels):
            if len(orders) >= self.max_orders:
                break
            # bid
            if buy_cap > 0:
                q = min(bid_base_q if lvl == 0 else self.max_qty, buy_cap, self.max_qty)
                if q > 0:
                    px = self._rp(bid_px - lvl * level_gap * tick)
                    if px > 0:
                        orders.append({"side": "buy", "type": "limit",
                                       "price": px, "qty": int(q)})
                        buy_cap -= q
            if len(orders) >= self.max_orders:
                break
            # ask
            if sell_cap > 0:
                q = min(ask_base_q if lvl == 0 else self.max_qty, sell_cap, self.max_qty)
                if q > 0:
                    px = self._rp(ask_px + lvl * level_gap * tick)
                    orders.append({"side": "sell", "type": "limit",
                                   "price": px, "qty": int(q)})
                    sell_cap -= q

        return orders[: self.max_orders]
