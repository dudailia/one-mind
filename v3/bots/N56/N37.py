import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with an online-calibrated short-term
    forecast, markout-based quote width and a fast-move (crash) guard."""

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.soft_pos = 0.6 * self.max_pos
        self.n = 0
        self.mids = []
        self.vol = self.tick
        self.slow_vol = self.tick
        self.avg_spread = None
        self.ema = None

        # Online ridge regression for the short-horizon forecast
        self.h = 8
        self.k = 5
        self.decay = 0.999
        self.xtx = np.zeros((self.k, self.k))
        self.xty = np.zeros(self.k)
        self.ridge = 60.0 * np.eye(self.k)
        self.pending = []
        self.cal_py = 0.0
        self.cal_pp = 20.0

        # Fill quality tracking
        self.last_pos = None
        self.last_cash = None
        self.fills = []
        self.markout_h = 5
        self.widen = 0.0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._step(obs)
        except Exception:
            return []

    @staticmethod
    def _clip(x, lo, hi):
        return max(lo, min(hi, x))

    def _valid(self, x):
        return x is not None and math.isfinite(x) and x > 0

    def _step(self, obs):
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        if not (self._valid(bb) and self._valid(ba) and self._valid(mid)):
            return []
        bb, ba, mid = float(bb), float(ba), float(mid)
        if ba <= bb:
            return []

        tick = self.tick
        spread = ba - bb
        self.n += 1

        self._update_stats(mid, spread)
        self._update_fills(mid, pos, cash)
        alpha = self._forecast(obs, mid)

        # Fast-move detection
        z = 0.0
        recent = 0.0
        if self.n > 30 and len(self.mids) > 10:
            base = max(self.slow_vol, 0.5 * tick)
            z = (mid - self.mids[-11]) / (base * math.sqrt(10.0))
            recent = mid - self.mids[-4]
        falling = z < -4.0 and recent < 0
        rising = z > 4.0 and recent > 0
        wide = spread > 4.0 * self.avg_spread + 2 * tick

        orders = []

        # Cut inventory that is on the wrong side of a violent move
        if falling and pos > 0 and not wide:
            self._take(orders, "sell", bb - 2 * tick, min(pos, 2 * self.max_qty))
            return orders
        if rising and pos < 0 and not wide:
            self._take(orders, "buy", ba + 2 * tick, min(-pos, 2 * self.max_qty))
            return orders

        # Take liquidity only when the calibrated edge exceeds the cost
        took_buy = took_sell = False
        cost = 0.5 * spread + tick + 0.5 * self.vol
        if self.n > 300 and not wide:
            if alpha > cost and pos < self.soft_pos and not falling:
                self._take(orders, "buy", ba,
                           min(self.max_qty, int(self.soft_pos - pos)))
                took_buy = True
            elif alpha < -cost and pos > -self.soft_pos and not rising:
                self._take(orders, "sell", bb,
                           min(self.max_qty, int(self.soft_pos + pos)))
                took_sell = True

        # Passive quotes around an inventory-adjusted reservation price
        half = max(tick, 0.35 * self.avg_spread, 0.6 * self.vol) + self.widen
        frac = self._clip(pos / float(self.max_pos), -1.0, 1.0)
        skew = 1.5 * half + 2.0 * self.vol
        res = mid + alpha - frac * skew

        bid = math.floor((res - half) / tick + 1e-6) * tick
        ask = math.ceil((res + half) / tick - 1e-6) * tick
        bid = min(bid, bb + tick, ba - tick)
        ask = max(ask, ba - tick, bb + tick)

        step = max(tick, math.ceil(0.5 * half / tick) * tick)
        load = abs(pos) / max(self.soft_pos, 1.0)
        add_scale = self._clip(1.0 - load, 0.0, 1.0)
        full = self.max_qty
        add_qty = int(math.ceil(full * add_scale)) if add_scale > 0 else 0
        buy_qty = add_qty if pos >= 0 else full
        sell_qty = add_qty if pos <= 0 else full

        quote_buy = not falling and not took_sell and buy_qty > 0
        quote_sell = not rising and not took_buy and sell_qty > 0

        buy_room = self.max_pos - pos
        sell_room = self.max_pos + pos
        for o in orders:
            if o["side"] == "buy":
                buy_room -= o["qty"]
            else:
                sell_room -= o["qty"]

        for lvl in range(3):
            if quote_buy and len(orders) < self.max_orders:
                q = min(buy_qty, buy_room)
                p = round(bid - lvl * step, 2)
                if q > 0 and p > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": p, "qty": int(q)})
                    buy_room -= q
            if quote_sell and len(orders) < self.max_orders:
                q = min(sell_qty, sell_room)
                p = round(ask + lvl * step, 2)
                if q > 0 and p > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": p, "qty": int(q)})
                    sell_room -= q
        return orders

    def _take(self, orders, side, price, qty):
        """Marketable limit orders, so the worst fill price is bounded."""
        price = round(max(price, self.tick), 2)
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_qty)
            orders.append({"side": side, "type": "limit",
                           "price": price, "qty": int(q)})
            qty -= q

    def _update_stats(self, mid, spread):
        if self.avg_spread is None:
            self.avg_spread = spread
            self.ema = mid
        else:
            s = min(spread, 3.0 * self.avg_spread + self.tick)
            self.avg_spread += 0.02 * (s - self.avg_spread)
            self.ema += 0.04 * (mid - self.ema)
        if self.mids:
            d = abs(mid - self.mids[-1])
            # 1.25 converts mean absolute change to a standard deviation
            self.vol += 0.06 * (1.25 * d - self.vol)
            capped = min(1.25 * d, 4.0 * self.slow_vol + self.tick)
            self.slow_vol += 0.01 * (capped - self.slow_vol)
            self.vol = max(self.vol, 0.1 * self.tick)
            self.slow_vol = max(self.slow_vol, 0.1 * self.tick)
        self.mids.append(mid)
        if len(self.mids) > 200:
            del self.mids[:100]

    def _update_fills(self, mid, pos, cash):
        if self.last_pos is not None:
            dpos = pos - self.last_pos
            dcash = cash - self.last_cash
            if dpos != 0 or abs(dcash) > 1e-9:
                self.fills.append((self.n, dpos, dcash))
        self.last_pos = pos
        self.last_cash = cash

        # Widen after losing fills, tighten after profitable ones
        while self.fills and self.n - self.fills[0][0] >= self.markout_h:
            _, dpos, dcash = self.fills.pop(0)
            edge = (dcash + dpos * mid) / max(abs(dpos), self.max_qty)
            edge = self._clip(edge, -5 * self.tick, 5 * self.tick)
            self.widen -= 0.05 * edge
        self.widen *= 0.999
        self.widen = self._clip(self.widen, 0.0, 6 * self.tick)

    def _features(self, obs, mid):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = sum(float(l[1]) for l in bids[:3])
        aq = sum(float(l[1]) for l in asks[:3])
        imb = (bq - aq) / (bq + aq) if bq + aq > 0 else 0.0

        b1 = float(bids[0][1]) if bids else 0.0
        a1 = float(asks[0][1]) if asks else 0.0
        top = (b1 - a1) / (b1 + a1) if b1 + a1 > 0 else 0.0

        vols = [float(v) for v in (obs.get("trade_volumes") or [])[-20:]]
        tot = sum(abs(v) for v in vols)
        flow = sum(vols) / tot if tot > 0 else 0.0

        v = max(self.vol, 0.25 * self.tick)
        mom = 0.0
        if len(self.mids) > 3:
            mom = (mid - self.mids[-4]) / (v * math.sqrt(3.0))
        dev = (mid - self.ema) / (v * 5.0)
        return np.array([imb, top, flow,
                         self._clip(mom, -4.0, 4.0) * 0.5,
                         self._clip(dev, -4.0, 4.0) * 0.5])

    def _forecast(self, obs, mid):
        x = self._features(obs, mid)
        scale = max(self.vol, 0.25 * self.tick) * math.sqrt(self.h)

        # Learn from the forecast made h steps ago, now that it has resolved
        if len(self.pending) >= self.h:
            x0, mid0, scale0, pred0 = self.pending.pop(0)
            y = self._clip((mid - mid0) / scale0, -4.0, 4.0)
            self.xtx = self.decay * self.xtx + np.outer(x0, x0)
            self.xty = self.decay * self.xty + x0 * y
            self.cal_py = self.decay * self.cal_py + pred0 * y
            self.cal_pp = self.decay * self.cal_pp + pred0 * pred0

        pred = 0.0
        if self.n > 60:
            beta = np.linalg.solve(self.xtx + self.ridge, self.xty)
            pred = self._clip(float(np.dot(beta, x)), -1.5, 1.5)
        if not math.isfinite(pred):
            pred = 0.0
        self.pending.append((x, mid, scale, pred))

        # Shrink by realised out-of-sample skill
        skill = self._clip(self.cal_py / (self.cal_pp + 5.0), 0.0, 1.0)
        return skill * pred * scale
