# Strategy: Slow anchor-reversion trader that estimates the exchange's ~300-step reference price itself, fades the mid's volatility-normalised deviation from that anchor (with extra pressure as the price nears the ±5% band edge), and works toward the resulting target inventory mainly with passive touch quotes, using small market orders only for large gaps or when it has gone idle.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.hist = []
        self.dev_hist = []
        self.anchor_win = 300
        self.last_pos = None
        self.idle = 0
        self.band = 0.05
        self.cur_orders = []
        self.pend_buy = 0
        self.pend_sell = 0
        self.cur_pos = 0

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _room(self, side):
        if side == "buy":
            return max(0, self.maxp - (self.cur_pos + self.pend_buy))
        return max(0, self.maxp + (self.cur_pos - self.pend_sell))

    def _add(self, side, typ, qty, price=None):
        if len(self.cur_orders) >= self.maxo:
            return
        qty = int(min(qty, self.maxq))
        qty = min(qty, self._room(side))
        if qty <= 0:
            return
        o = {"side": side, "type": typ, "qty": int(qty)}
        if typ == "limit":
            if price is None or price <= 0:
                return
            o["price"] = self._rp(price)
        self.cur_orders.append(o)
        if side == "buy":
            self.pend_buy += qty
        else:
            self.pend_sell += qty

    def on_tick(self, obs: dict) -> list:
        pos = int(obs.get("position", 0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(obs.get("best_ask", 0.0) or 0.0)
        tp = list(obs.get("trade_prices", []) or [])

        if not (mid > 0) or math.isnan(mid):
            if bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            elif tp:
                mid = float(tp[-1])
            else:
                return []
        if bb <= 0 or ba <= 0 or ba <= bb or math.isnan(bb) or math.isnan(ba):
            bb = mid - self.tick
            ba = mid + self.tick

        # idle tracking
        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        # reference-price proxy: blend of mid and recent trade prints
        if tp:
            recent = float(np.mean(tp[-5:]))
            sample = 0.5 * mid + 0.5 * recent
        else:
            sample = mid
        self.hist.append(sample)
        if len(self.hist) > self.anchor_win + 50:
            self.hist = self.hist[-self.anchor_win:]

        anchor = float(np.mean(self.hist[-self.anchor_win:]))
        if not (anchor > 0):
            anchor = mid
        dev = (mid - anchor) / anchor
        self.dev_hist.append(dev)
        if len(self.dev_hist) > self.anchor_win:
            self.dev_hist = self.dev_hist[-self.anchor_win:]

        d = np.array(self.dev_hist)
        std = float(math.sqrt(float(np.mean(d * d)))) if len(d) > 5 else 0.0
        std = max(std, 1e-4)
        z = dev / std
        b = dev / self.band  # fraction of band used

        signal = -math.tanh(0.6 * z + 8.0 * b)
        warm = min(1.0, len(self.hist) / 100.0)
        target = signal * self.maxp * warm
        target = int(round(target / 5.0) * 5)
        target = max(-self.maxp, min(self.maxp, target))

        gap = target - pos

        self.cur_orders = []
        self.pend_buy = 0
        self.pend_sell = 0
        self.cur_pos = pos

        spread_ticks = int(round((ba - bb) / self.tick))
        inside = spread_ticks > 2

        # aggressive component: large gaps or idling
        if abs(gap) >= 25:
            side = "buy" if gap > 0 else "sell"
            self._add(side, "market", min(self.maxq, max(2, abs(gap) // 4)))
        elif self.idle >= 2:
            if gap != 0:
                side = "buy" if gap > 0 else "sell"
                self._add(side, "market", min(abs(gap), 4))
            else:
                if pos >= self.maxp - 2:
                    side = "sell"
                elif pos <= -self.maxp + 2:
                    side = "buy"
                else:
                    side = "buy" if np.random.rand() < 0.5 else "sell"
                self._add(side, "market", 2)

        # passive component toward target
        if gap > 0:
            q = abs(gap)
            p1 = bb + self.tick if inside else bb
            self._add("buy", "limit", min(self.maxq, q), p1)
            if q > self.maxq:
                self._add("buy", "limit", min(self.maxq, q - self.maxq), bb - self.tick)
            self._add("sell", "limit", 2, ba + self.tick)
        elif gap < 0:
            q = abs(gap)
            p1 = ba - self.tick if inside else ba
            self._add("sell", "limit", min(self.maxq, q), p1)
            if q > self.maxq:
                self._add("sell", "limit", min(self.maxq, q - self.maxq), ba + self.tick)
            self._add("buy", "limit", 2, bb - self.tick)
        else:
            self._add("buy", "limit", 3, bb)
            self._add("sell", "limit", 3, ba)

        return list(self.cur_orders)
