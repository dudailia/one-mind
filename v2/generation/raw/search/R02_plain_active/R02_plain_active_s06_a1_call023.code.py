# Strategy: Inventory-skewed market maker that quotes around an order-book/trade-flow adjusted microprice, layers passive orders inside or at the touch, and fires small signal-driven market orders whenever it has been idle for two steps so it always stays active.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.last_pos = 0
        self.idle = 0
        self.ref = None
        self.prev_mid = None
        self.vol = 0.0
        self.sig_ema = 0.0
        self.alt = 1

    def on_tick(self, obs: dict) -> list:
        try:
            return self.logic(obs)
        except Exception:
            return []

    def floor_px(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, 6)

    def ceil_px(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, 6)

    def logic(self, obs):
        t = self.tick
        pos = int(obs.get("position", 0))
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        mid = obs.get("mid")

        def ok(x):
            return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

        if not ok(mid):
            if ok(best_bid) and ok(best_ask):
                mid = 0.5 * (best_bid + best_ask)
            elif self.prev_mid is not None:
                mid = self.prev_mid
            else:
                return []
        if not ok(best_bid):
            best_bid = mid - t
        if not ok(best_ask):
            best_ask = mid + t
        if best_ask <= best_bid:
            best_ask = best_bid + t
        spread = best_ask - best_bid

        # volatility estimate
        if self.prev_mid is not None:
            dm = abs(mid - self.prev_mid)
            self.vol = 0.95 * self.vol + 0.05 * dm
        self.prev_mid = mid

        # reference price estimate for band
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        last_px = tp[-1] if len(tp) > 0 and ok(tp[-1]) else mid
        if self.ref is None:
            self.ref = float(np.mean([p for p in tp if ok(p)])) if len(tp) > 0 else mid
        else:
            self.ref += (last_px - self.ref) / 300.0
        lo_band = self.ref * 0.955
        hi_band = self.ref * 1.045

        # microprice
        bq = float(bids[0][1]) if len(bids) > 0 else 1.0
        aq = float(asks[0][1]) if len(asks) > 0 else 1.0
        if bq + aq > 0:
            micro = (best_bid * aq + best_ask * bq) / (bq + aq)
        else:
            micro = mid

        # depth imbalance, weighted toward the top
        wb = 0.0
        wa = 0.0
        for i, lvl in enumerate(bids[:5]):
            wb += float(lvl[1]) / (1.0 + i)
        for i, lvl in enumerate(asks[:5]):
            wa += float(lvl[1]) / (1.0 + i)
        imb = (wb - wa) / (wb + wa) if (wb + wa) > 0 else 0.0

        # recent trade flow
        flow = 0.0
        if len(tv) > 0:
            recent = np.asarray(tv[-10:], dtype=float)
            tot = float(np.sum(np.abs(recent)))
            if tot > 0:
                flow = float(np.sum(recent)) / tot

        raw_sig = 0.6 * imb + 0.4 * flow
        self.sig_ema = 0.7 * self.sig_ema + 0.3 * raw_sig
        sig = max(-1.0, min(1.0, self.sig_ema))

        unit = max(spread, 2 * t, self.vol)
        inv_frac = pos / float(self.max_pos)
        fair = micro + 0.35 * sig * unit
        res = fair - 1.2 * inv_frac * unit
        half = max(0.25 * spread, t, 0.5 * self.vol)

        # passive quotes: at most one tick inside the touch, never crossing
        bid_px = res - half
        ask_px = res + half
        improve_bid = best_bid + t if spread > 2 * t + 1e-9 else best_bid
        improve_ask = best_ask - t if spread > 2 * t + 1e-9 else best_ask
        bid_px = min(bid_px, improve_bid, best_ask - t)
        ask_px = max(ask_px, improve_ask, best_bid + t)
        bid_px = self.floor_px(bid_px)
        ask_px = self.ceil_px(ask_px)
        bid_px = max(min(bid_px, self.floor_px(hi_band)), self.ceil_px(lo_band))
        ask_px = min(max(ask_px, self.ceil_px(lo_band)), self.floor_px(hi_band))
        if ask_px <= bid_px:
            ask_px = round(bid_px + t, 6)

        orders = []
        buy_cap = self.max_pos - pos
        sell_cap = self.max_pos + pos

        # urgent inventory control / activity forcing via market orders
        mkt_buy = 0
        mkt_sell = 0
        if pos >= 0.8 * self.max_pos:
            mkt_sell = min(self.max_qty, 6)
        elif pos <= -0.8 * self.max_pos:
            mkt_buy = min(self.max_qty, 6)
        elif self.idle >= 2:
            if abs(pos) > 30:
                d = -1 if pos > 0 else 1
            elif abs(sig) > 0.05:
                d = 1 if sig > 0 else -1
            else:
                d = self.alt
                self.alt = -self.alt
            q = 3
            if d > 0:
                mkt_buy = min(q, buy_cap)
            else:
                mkt_sell = min(q, sell_cap)

        if mkt_buy > 0:
            orders.append({"side": "buy", "type": "market", "qty": int(mkt_buy)})
            buy_cap -= mkt_buy
        if mkt_sell > 0:
            orders.append({"side": "sell", "type": "market", "qty": int(mkt_sell)})
            sell_cap -= mkt_sell

        # size skew: lean against inventory
        buy_scale = max(0.2, 1.0 - max(0.0, inv_frac))
        sell_scale = max(0.2, 1.0 + min(0.0, inv_frac))

        levels = [(0, 1.0), (2, 0.6), (5, 0.4)]
        for off, frac in levels:
            if len(orders) >= self.max_orders - 1:
                break
            q = int(round(self.max_qty * frac * buy_scale))
            q = min(q, self.max_qty, buy_cap)
            px = round(bid_px - off * t, 6)
            if q > 0 and px > 0:
                orders.append({"side": "buy", "type": "limit", "price": float(px), "qty": int(q)})
                buy_cap -= q
            if len(orders) >= self.max_orders:
                break
            q = int(round(self.max_qty * frac * sell_scale))
            q = min(q, self.max_qty, sell_cap)
            px = round(ask_px + off * t, 6)
            if q > 0 and px > 0:
                orders.append({"side": "sell", "type": "limit", "price": float(px), "qty": int(q)})
                sell_cap -= q

        return orders[: self.max_orders]
