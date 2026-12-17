# Strategy: Combines top-of-book depth imbalance with recent signed trade flow into a short-horizon fair-value signal, steers inventory toward a signal-proportional target with small market orders, and quotes skewed passive limit orders around the fair value.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.ema_fast = None
        self.ema_slow = None
        self.vol = None
        self.last_pos = 0
        self.idle = 0
        self.sig_ema = 0.0

    def _f(self, x, default):
        try:
            v = float(x)
            if math.isnan(v) or math.isinf(v):
                return default
            return v
        except Exception:
            return default

    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            mid = self._f(obs.get("mid"), None)
            bids = obs.get("bids") or []
            asks = obs.get("asks") or []
            bb = self._f(obs.get("best_bid"), None)
            ba = self._f(obs.get("best_ask"), None)
            if bb is None and bids:
                bb = self._f(bids[0][0], None)
            if ba is None and asks:
                ba = self._f(asks[0][0], None)
            tp = obs.get("trade_prices") or []
            if mid is None:
                if bb is not None and ba is not None:
                    mid = 0.5 * (bb + ba)
                elif tp:
                    mid = self._f(tp[-1], None)
            if mid is None or mid <= 0:
                return []
            if bb is None:
                bb = mid - self.tick
            if ba is None:
                ba = mid + self.tick
            if ba <= bb:
                ba = bb + self.tick
            spread = ba - bb
            pos = int(obs.get("position", 0) or 0)

            # volatility / trend trackers
            if self.ema_fast is None:
                self.ema_fast = mid
                self.ema_slow = mid
                self.vol = max(spread, self.tick)
            r = abs(mid - self.ema_fast)
            self.vol = 0.97 * self.vol + 0.03 * max(r, self.tick * 0.5)
            self.ema_fast += 0.3 * (mid - self.ema_fast)
            self.ema_slow += 0.05 * (mid - self.ema_slow)

            # depth imbalance (weighted toward top levels)
            bq = 0.0
            aq = 0.0
            for i, lv in enumerate(bids[:5]):
                bq += self._f(lv[1], 0.0) / (1.0 + i)
            for i, lv in enumerate(asks[:5]):
                aq += self._f(lv[1], 0.0) / (1.0 + i)
            imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

            # signed trade flow over the last ~15 trades
            tv = obs.get("trade_volumes") or []
            recent = [self._f(v, 0.0) for v in tv[-15:]]
            if recent:
                tot = sum(abs(v) for v in recent)
                flow = sum(recent) / tot if tot > 0 else 0.0
            else:
                flow = 0.0

            # short-term momentum relative to slow EMA, normalized by vol
            mom = (self.ema_fast - self.ema_slow) / max(self.vol * 4.0, self.tick)
            mom = max(-1.0, min(1.0, mom))

            raw = 0.5 * imb + 0.35 * flow + 0.15 * mom
            self.sig_ema = 0.6 * self.sig_ema + 0.4 * raw
            sig = max(-1.0, min(1.0, self.sig_ema))

            # target inventory
            target = int(round(sig * self.max_pos * 0.8))
            target = max(-self.max_pos, min(self.max_pos, target))

            # idle tracking
            if pos != self.last_pos:
                self.idle = 0
            else:
                self.idle += 1
            self.last_pos = pos

            gap = target - pos
            n = 0
            # aggressive step toward target when gap is meaningful or we've been idle
            if abs(gap) >= 15 or (self.idle >= 2 and gap != 0):
                q = min(self.max_qty, max(1, abs(gap) // 2 if abs(gap) >= 15 else abs(gap)))
                q = min(q, self.max_qty)
                side = "buy" if gap > 0 else "sell"
                orders.append({"side": side, "type": "market", "qty": int(q)})
                n += 1
                pos_after = pos + (q if gap > 0 else -q)
            elif self.idle >= 2:
                # at target but idle: small nudge in signal direction (or toward flat)
                if abs(pos) < self.max_pos - 2:
                    side = "buy" if (sig > 0 or (sig == 0 and pos < 0)) else "sell"
                else:
                    side = "sell" if pos > 0 else "buy"
                orders.append({"side": side, "type": "market", "qty": 2})
                n += 1
                pos_after = pos + (2 if side == "buy" else -2)
            else:
                pos_after = pos

            # passive skewed quotes around fair value
            fair = mid + sig * spread * 0.5 + imb * self.tick
            inv_skew = -(pos_after / float(self.max_pos)) * max(spread, 2 * self.tick)
            half = max(spread * 0.5, self.tick)
            bid_px = self._rt(min(fair + inv_skew - half, ba - self.tick))
            ask_px = self._rt(max(fair + inv_skew + half, bb + self.tick))
            if ask_px <= bid_px:
                ask_px = self._rt(bid_px + self.tick)

            room_buy = self.max_pos - pos_after
            room_sell = self.max_pos + pos_after
            base = 5
            bq_sz = int(max(0, min(self.max_qty, room_buy, base + (3 if sig > 0.2 else 0))))
            aq_sz = int(max(0, min(self.max_qty, room_sell, base + (3 if sig < -0.2 else 0))))

            if bq_sz > 0 and n < self.max_orders and bid_px > 0:
                orders.append({"side": "buy", "type": "limit", "price": float(bid_px), "qty": bq_sz})
                n += 1
            if aq_sz > 0 and n < self.max_orders:
                orders.append({"side": "sell", "type": "limit", "price": float(ask_px), "qty": aq_sz})
                n += 1

            # second, deeper layer
            if n + 2 <= self.max_orders:
                b2 = self._rt(bid_px - max(spread, self.tick))
                a2 = self._rt(ask_px + max(spread, self.tick))
                s2b = int(max(0, min(4, room_buy - bq_sz)))
                s2a = int(max(0, min(4, room_sell - aq_sz)))
                if s2b > 0 and b2 > 0:
                    orders.append({"side": "buy", "type": "limit", "price": float(b2), "qty": s2b})
                if s2a > 0:
                    orders.append({"side": "sell", "type": "limit", "price": float(a2), "qty": s2a})
        except Exception:
            return []
        return orders
