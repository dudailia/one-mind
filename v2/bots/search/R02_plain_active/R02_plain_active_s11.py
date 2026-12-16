# Strategy: Skewed market maker that quotes around a microprice-plus-order-flow fair value, takes liquidity on strong flow signals, flattens excess inventory, and forces small trades whenever the position sits unchanged for two steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.last_pos = None
        self.idle = 0
        self.ema_fast = None
        self.ema_slow = None
        self.vol = None
        self.prev_mid = None

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0))
        if self.last_pos is None or pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        mid = obs.get("mid", None)
        bb = bids[0][0] if bids else obs.get("best_bid", None)
        ba = asks[0][0] if asks else obs.get("best_ask", None)

        def ok(x):
            return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        if not ok(mid):
            if ok(bb) and ok(ba):
                mid = 0.5 * (bb + ba)
            elif tp:
                mid = float(tp[-1])
            else:
                return []
        if not ok(bb):
            bb = mid - tick
        if not ok(ba):
            ba = mid + tick
        if ba <= bb:
            bb, ba = mid - tick, mid + tick
        spread = ba - bb
        spread_ticks = max(1, int(round(spread / tick)))

        # Volatility / momentum
        if self.prev_mid is None:
            self.prev_mid = mid
            self.ema_fast = mid
            self.ema_slow = mid
            self.vol = tick
        dm = abs(mid - self.prev_mid)
        self.vol = 0.95 * self.vol + 0.05 * max(dm, 0.25 * tick)
        self.prev_mid = mid
        self.ema_fast += 0.3 * (mid - self.ema_fast)
        self.ema_slow += 0.05 * (mid - self.ema_slow)
        mom = (self.ema_fast - self.ema_slow) / max(self.vol * 3.0, tick)

        # Book imbalance (top 3 levels)
        bq = sum(float(q) for _, q in bids[:3]) if bids else 0.0
        aq = sum(float(q) for _, q in asks[:3]) if asks else 0.0
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        # Microprice from top level
        tbq = float(bids[0][1]) if bids else 1.0
        taq = float(asks[0][1]) if asks else 1.0
        micro = (bb * taq + ba * tbq) / (tbq + taq) if (tbq + taq) > 0 else mid

        # Signed trade flow, recency-weighted
        flow = 0.0
        if tv:
            v = np.asarray(tv[-20:], dtype=float)
            w = np.linspace(0.3, 1.0, len(v))
            den = float(np.sum(np.abs(v) * w))
            if den > 0:
                flow = float(np.sum(v * w)) / den

        signal = 0.35 * imb + 0.4 * flow + 0.25 * math.tanh(mom)
        signal = max(-1.0, min(1.0, signal))

        # Price band
        if tp:
            ref = float(np.mean(tp))
        else:
            ref = mid
        lo = ref * 0.955
        hi = ref * 1.045

        orders = []
        buy_cap = self.max_pos - pos
        sell_cap = self.max_pos + pos
        inv = pos / float(self.max_pos)

        # --- Taker decisions ---
        mkt_side = None
        mkt_qty = 0
        if abs(pos) > 0.8 * self.max_pos:
            mkt_side = "sell" if pos > 0 else "buy"
            mkt_qty = min(self.max_qty, max(3, abs(pos) - int(0.6 * self.max_pos)))
        elif abs(signal) > 0.6 and spread_ticks <= 2:
            d = 1 if signal > 0 else -1
            if d * pos < 0.6 * self.max_pos:
                mkt_side = "buy" if d > 0 else "sell"
                mkt_qty = 3
        elif self.idle >= 2:
            if pos > 0.3 * self.max_pos:
                mkt_side = "sell"
            elif pos < -0.3 * self.max_pos:
                mkt_side = "buy"
            elif abs(signal) > 0.05:
                mkt_side = "buy" if signal > 0 else "sell"
            elif pos != 0:
                mkt_side = "sell" if pos > 0 else "buy"
            else:
                mkt_side = "buy" if np.random.rand() < 0.5 else "sell"
            mkt_qty = 1 if abs(signal) < 0.3 else 2

        if mkt_side == "buy" and buy_cap <= 0:
            mkt_side = "sell"
        if mkt_side == "sell" and sell_cap <= 0:
            mkt_side = "buy"

        if mkt_side is not None and mkt_qty > 0:
            cap = buy_cap if mkt_side == "buy" else sell_cap
            q = int(min(mkt_qty, cap, self.max_qty))
            if q > 0:
                orders.append({"side": mkt_side, "type": "market", "qty": q})
                if mkt_side == "buy":
                    buy_cap -= q
                    sell_cap += q
                else:
                    sell_cap -= q
                    buy_cap += q

        # --- Passive quotes ---
        if spread_ticks >= 3:
            bid_px = bb + tick
            ask_px = ba - tick
        else:
            bid_px = bb
            ask_px = ba

        skew_ticks = int(round(inv * 3))
        bid_px -= max(0, skew_ticks) * tick
        ask_px -= max(0, skew_ticks) * tick  # long: sell more aggressively
        bid_px -= min(0, skew_ticks) * tick  # short: buy more aggressively
        ask_px -= min(0, skew_ticks) * tick

        fair_shift = signal * 0.5 * spread + (micro - mid)
        if fair_shift > 0.5 * tick:
            bid_px += tick
        elif fair_shift < -0.5 * tick:
            ask_px -= tick

        # Keep passive: never cross the book with quotes
        bid_px = min(bid_px, ba - tick)
        ask_px = max(ask_px, bb + tick)
        if ask_px <= bid_px:
            ask_px = bid_px + tick

        bid_px = min(max(bid_px, lo), hi)
        ask_px = min(max(ask_px, lo), hi)
        if ask_px <= bid_px:
            ask_px = bid_px + tick

        bid_px = self._rp(bid_px)
        ask_px = self._rp(ask_px)

        base = self.max_qty
        bid_q = int(round(base * max(0.0, 1.0 - max(0.0, inv) * 1.2) * (1.0 + 0.3 * signal)))
        ask_q = int(round(base * max(0.0, 1.0 + min(0.0, inv) * 1.2) * (1.0 - 0.3 * signal)))
        bid_q = max(0, min(bid_q, self.max_qty, buy_cap))
        ask_q = max(0, min(ask_q, self.max_qty, sell_cap))

        if bid_q > 0 and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit", "price": float(bid_px), "qty": int(bid_q)})
            buy_cap -= bid_q
        if ask_q > 0 and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit", "price": float(ask_px), "qty": int(ask_q)})
            sell_cap -= ask_q

        # Deeper layers
        for k in (2, 4):
            if len(orders) >= self.max_orders:
                break
            q = int(max(1, self.max_qty // 2))
            qb = min(q, buy_cap)
            if qb > 0 and inv < 0.5:
                p = self._rp(min(max(bid_px - k * tick, lo), hi))
                orders.append({"side": "buy", "type": "limit", "price": float(p), "qty": int(qb)})
                buy_cap -= qb
            if len(orders) >= self.max_orders:
                break
            qs = min(q, sell_cap)
            if qs > 0 and inv > -0.5:
                p = self._rp(min(max(ask_px + k * tick, lo), hi))
                orders.append({"side": "sell", "type": "limit", "price": float(p), "qty": int(qs)})
                sell_cap -= qs

        return orders[: self.max_orders]
