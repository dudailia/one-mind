# Strategy: Lagged-return echo trader that learns online (RLS) how delayed mid-price moves from 30-120 steps ago predict the next 10-step volatility-normalised return, controlling for recent 8/30-step returns and EMA trend so only the delayed-echo component drives its target inventory, which it tracks with small market orders and passive touch quotes.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxpos = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxorders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.cap = 320
        self.vol = None
        self.ef = None
        self.es = None
        self.d = 7
        self.w = np.zeros(self.d)
        self.P = np.eye(self.d) * 5.0
        self.lam = 0.997
        self.H = 10
        self.pending = []
        self.fvar = 1e-4
        self.nupd = 0
        self.last_pos = None
        self.idle = 0
        self.alt = 1

    def _ret(self, a, b):
        n = len(self.mids)
        return (self.mids[n - 1 - a] - self.mids[n - 1 - b]) / (self.vol * math.sqrt(b - a))

    def _rls(self, x, y):
        Px = self.P.dot(x)
        den = self.lam + float(x.dot(Px))
        if den <= 1e-12:
            return
        k = Px / den
        e = y - float(self.w.dot(x))
        self.w = self.w + k * e
        self.P = (self.P - np.outer(k, Px)) / self.lam
        self.P = 0.5 * (self.P + self.P.T)
        tr = float(np.trace(self.P))
        if not np.isfinite(tr) or tr > 1e4:
            self.P = np.eye(self.d) * 5.0
        if not np.all(np.isfinite(self.w)):
            self.w = np.zeros(self.d)
        self.nupd += 1

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        mid = obs.get("mid", None)
        try:
            mid = float(mid)
        except Exception:
            mid = None
        if mid is None or not math.isfinite(mid) or mid <= 0:
            if self.mids:
                mid = self.mids[-1]
            else:
                return []
        best_bid = float(bids[0][0]) if bids else mid - self.tick
        best_ask = float(asks[0][0]) if asks else mid + self.tick
        spread = best_ask - best_bid

        # idle tracking
        if self.last_pos is None or pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # state updates
        if self.mids:
            dm = abs(mid - self.mids[-1])
            if self.vol is None:
                self.vol = max(dm, self.tick)
            else:
                self.vol = 0.97 * self.vol + 0.03 * dm
        if self.vol is None:
            self.vol = self.tick
        self.vol = max(self.vol, 0.3 * self.tick)
        self.mids.append(mid)
        if len(self.mids) > self.cap:
            self.mids = self.mids[-self.cap:]
        if self.ef is None:
            self.ef = mid
            self.es = mid
        else:
            self.ef += (2.0 / 21.0) * (mid - self.ef)
            self.es += (2.0 / 101.0) * (mid - self.es)

        # resolve pending forecasts
        while self.pending and self.pending[0][0] <= step - self.H:
            _, x0, m0 = self.pending.pop(0)
            y = (mid - m0) / (self.vol * math.sqrt(self.H))
            y = max(-4.0, min(4.0, y))
            self._rls(x0, y)

        target = 0
        f = 0.0
        n = len(self.mids)
        if n > 121:
            L1 = self._ret(30, 50)
            L2 = self._ret(50, 80)
            L3 = self._ret(80, 120)
            r8 = self._ret(0, 8)
            r30 = self._ret(0, 30)
            tr = (self.ef - self.es) / (self.vol * 10.0)
            x = np.array([L1, L2, L3, r8, r30, tr, 1.0])
            x = np.clip(x, -5.0, 5.0)
            self.pending.append((step, x, mid))
            if len(self.pending) > 50:
                self.pending = self.pending[-50:]
            f = float(self.w[:3].dot(x[:3]))
            self.fvar = 0.98 * self.fvar + 0.02 * f * f
            z = f / math.sqrt(self.fvar + 1e-12)
            conf = min(1.0, self.nupd / 150.0)
            target = int(round(self.maxpos * 0.85 * conf * math.tanh(0.8 * z)))
        target = max(-self.maxpos, min(self.maxpos, target))

        orders = []
        room_buy = self.maxpos - pos
        room_sell = self.maxpos + pos
        diff = target - pos

        if abs(diff) >= 3:
            q = min(self.maxq, abs(diff) // 2 + 1)
            if diff > 0:
                q = min(q, room_buy)
                if q > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
                    room_buy -= q
            else:
                q = min(q, room_sell)
                if q > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                    room_sell -= q
        elif self.idle >= 2:
            # keep active: nudge toward target or alternate around it
            if diff > 0:
                side = "buy"
            elif diff < 0:
                side = "sell"
            else:
                if f > 0:
                    side = "buy"
                elif f < 0:
                    side = "sell"
                else:
                    side = "buy" if self.alt > 0 else "sell"
                    self.alt = -self.alt
            if side == "buy" and room_buy > 0:
                orders.append({"side": "buy", "type": "market", "qty": 1})
                room_buy -= 1
            elif side == "sell" and room_sell > 0:
                orders.append({"side": "sell", "type": "market", "qty": 1})
                room_sell -= 1

        # passive quotes at/inside the touch, skewed toward target
        improve = spread > 1.5 * self.tick
        bid_px = round(best_bid + (self.tick if improve else 0.0), 2)
        ask_px = round(best_ask - (self.tick if improve else 0.0), 2)
        if ask_px <= bid_px:
            bid_px = round(best_bid, 2)
            ask_px = round(best_ask, 2)
        rem = target - pos
        bq = 2 + max(0, min(6, rem))
        sq = 2 + max(0, min(6, -rem))
        bq = min(bq, self.maxq, room_buy)
        sq = min(sq, self.maxq, room_sell)
        if bq > 0 and len(orders) < self.maxorders:
            orders.append({"side": "buy", "type": "limit", "price": float(bid_px), "qty": int(bq)})
        if sq > 0 and len(orders) < self.maxorders:
            orders.append({"side": "sell", "type": "limit", "price": float(ask_px), "qty": int(sq)})
        return orders
