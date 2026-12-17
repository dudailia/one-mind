# Strategy: Fast order-flow-imbalance (OFI) momentum trader that measures quote-driven supply/demand pressure from step-to-step changes in prices and sizes at the top three book levels (not depth levels, trade prints or price trends), normalises it by its own rolling scale, holds a short-lived directional inventory (~4-step half-life) in the direction of that pressure, and rebalances with touch-improving limit orders plus small market orders when pressure is strong or it has been idle.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_bids = None
        self.prev_asks = None
        self.level_w = [1.0, 0.5, 0.25]
        self.alpha = 1.0 - 0.5 ** (1.0 / 4.0)  # ~4-step half-life
        self.ofi_ema = 0.0
        self.abs_hist = []
        self.hist_len = 120
        self.last_pos = None
        self.idle = 0
        self.flip = 1
        self.n = 0

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _room(self, side, pos):
        return self.max_pos - pos if side == "buy" else self.max_pos + pos

    def _clip(self, side, qty, pos):
        return int(max(0, min(qty, self.max_qty, self._room(side, pos))))

    @staticmethod
    def _levels(book, k):
        out = []
        if book:
            for lv in book[:k]:
                try:
                    p = float(lv[0]); q = float(lv[1])
                    if p > 0 and q >= 0 and not math.isnan(p) and not math.isnan(q):
                        out.append((p, q))
                except Exception:
                    continue
        return out

    def _level_ofi(self, b0, b1, a0, a1):
        # Cont-Kukanov-Stoikov order flow imbalance for one level
        pb0, qb0 = b0
        pb1, qb1 = b1
        pa0, qa0 = a0
        pa1, qa1 = a1
        e = 0.0
        if pb1 >= pb0:
            e += qb1
        if pb1 <= pb0:
            e -= qb0
        if pa1 <= pa0:
            e -= qa1
        if pa1 >= pa0:
            e += qa0
        return e

    def on_tick(self, obs: dict) -> list:
        try:
            mid = float(obs.get("mid", 0.0) or 0.0)
            pos = int(obs.get("position", 0) or 0)
            if not (mid > 0) or math.isnan(mid) or math.isinf(mid):
                return []
            bb = obs.get("best_bid", None)
            ba = obs.get("best_ask", None)
            bb = float(bb) if bb and bb > 0 else mid - self.tick
            ba = float(ba) if ba and ba > 0 else mid + self.tick
            if ba <= bb:
                ba = bb + self.tick
            spread = ba - bb

            if self.last_pos is not None and pos != self.last_pos:
                self.idle = 0
            else:
                self.idle += 1
            self.last_pos = pos
            self.n += 1

            bids = self._levels(obs.get("bids", []), 3)
            asks = self._levels(obs.get("asks", []), 3)

            # --- order flow imbalance from quote changes ---
            e = 0.0
            if self.prev_bids is not None and bids and asks:
                k = min(len(bids), len(asks), len(self.prev_bids), len(self.prev_asks), 3)
                for i in range(k):
                    e += self.level_w[i] * self._level_ofi(
                        self.prev_bids[i], bids[i], self.prev_asks[i], asks[i])
            if bids and asks:
                self.prev_bids = bids
                self.prev_asks = asks

            self.abs_hist.append(abs(e))
            if len(self.abs_hist) > self.hist_len:
                self.abs_hist = self.abs_hist[-self.hist_len:]
            scale = float(np.mean(self.abs_hist)) if self.abs_hist else 0.0
            if scale <= 1e-9:
                scale = 1.0
            x = max(-6.0, min(6.0, e / scale))
            self.ofi_ema = (1.0 - self.alpha) * self.ofi_ema + self.alpha * x

            conf = min(1.0, self.n / 20.0)
            z = self.ofi_ema / 0.6
            target = int(round(self.max_pos * 0.8 * conf * math.tanh(z)))
            target = max(-self.max_pos, min(self.max_pos, target))

            gap = target - pos
            orders = []
            strong = abs(z) > 1.2

            if abs(gap) >= 1:
                side = "buy" if gap > 0 else "sell"
                need = abs(gap)
                cur = pos
                if (strong and need >= 4) or self.idle >= 2:
                    mq = need if strong else min(3, need)
                    q = self._clip(side, mq, cur)
                    if q > 0:
                        orders.append({"side": side, "type": "market", "qty": q})
                        need -= q
                        cur += q if side == "buy" else -q
                # passive remainder, improving the touch when the spread allows
                while need > 0 and len(orders) < min(3, self.max_orders):
                    q = self._clip(side, need, cur)
                    if q <= 0:
                        break
                    if side == "buy":
                        px = bb + self.tick if spread > 2.5 * self.tick else bb
                    else:
                        px = ba - self.tick if spread > 2.5 * self.tick else ba
                    orders.append({"side": side, "type": "limit",
                                   "price": self._rp(px), "qty": q})
                    need -= q
                    cur += q if side == "buy" else -q
            elif self.idle >= 2:
                side = "buy" if self.flip > 0 else "sell"
                if self._clip(side, 1, pos) == 0:
                    side = "sell" if side == "buy" else "buy"
                q = self._clip(side, 1, pos)
                if q > 0:
                    orders.append({"side": side, "type": "market", "qty": q})
                self.flip = -self.flip

            return orders[: self.max_orders]
        except Exception:
            return []
