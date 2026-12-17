# Strategy: Fades order flow that is being absorbed (heavy signed volume that fails to move price), tilted by deep-book support and by distance to the exchange price band, trading one-sided toward a target position.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.ref = None
        self.ref_alpha = 2.0 / 301.0
        self.sig = 0.0
        self.sig_alpha = 0.3
        self.last_pos = None
        self.idle = 0
        self.flip = 1

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _absorption(self, prices, vols):
        n = min(len(prices), len(vols))
        if n < 8:
            return 0.0
        p = np.asarray(prices[-n:], dtype=float)
        v = np.asarray(vols[-n:], dtype=float)
        if not np.all(np.isfinite(p)) or not np.all(np.isfinite(v)):
            return 0.0
        w = min(20, n - 1)
        dv = v[-w:]
        tot = float(np.sum(np.abs(dv)))
        if tot <= 0:
            return 0.0
        flow = float(np.sum(dv)) / tot
        if abs(flow) < 1e-9:
            return 0.0
        diffs = np.diff(p)
        sigma = float(np.std(diffs)) + 0.5 * self.tick
        dp_z = (p[-1] - p[-1 - w]) / (sigma * math.sqrt(w))
        # efficiency: how much of the expected move the flow actually produced
        eff = dp_z * (1.0 if flow > 0 else -1.0)
        absorbed = min(max(1.0 - eff, 0.0), 1.0)
        return -flow * absorbed

    def _deep_book(self, bids, asks):
        bd = sum(float(q) for _, q in bids[1:5]) if len(bids) > 1 else 0.0
        ad = sum(float(q) for _, q in asks[1:5]) if len(asks) > 1 else 0.0
        s = bd + ad
        if s <= 0:
            return 0.0
        return (bd - ad) / s

    def _add(self, orders, room, side, typ, qty, price=None):
        # room is a mutable list: [buy_room, sell_room]
        if len(orders) >= self.max_orders:
            return 0
        qty = int(min(qty, self.max_q))
        if side == "buy":
            qty = min(qty, room[0])
        else:
            qty = min(qty, room[1])
        if qty <= 0:
            return 0
        o = {"side": side, "type": typ, "qty": int(qty)}
        if typ == "limit":
            if price is None or price <= 0:
                return 0
            o["price"] = self._rp(price)
        orders.append(o)
        if side == "buy":
            room[0] -= qty
        else:
            room[1] -= qty
        return qty

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        pos = int(obs.get("position", 0))
        mid = obs.get("mid")
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        if mid is None or not math.isfinite(float(mid)) or float(mid) <= 0:
            return []
        mid = float(mid)
        if best_bid is None or not math.isfinite(float(best_bid)) or float(best_bid) <= 0:
            best_bid = mid - self.tick
        if best_ask is None or not math.isfinite(float(best_ask)) or float(best_ask) <= 0:
            best_ask = mid + self.tick
        best_bid = float(best_bid)
        best_ask = float(best_ask)

        # activity tracking
        if self.last_pos is None or pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # reference price estimate (exchange band anchor)
        if self.ref is None:
            self.ref = mid
        else:
            self.ref += self.ref_alpha * (mid - self.ref)

        A = self._absorption(obs.get("trade_prices") or [], obs.get("trade_volumes") or [])
        D = self._deep_book(bids, asks)
        dev = (mid - self.ref) / (0.05 * self.ref) if self.ref > 0 else 0.0
        B = -min(max((abs(dev) - 0.6) / 0.4, 0.0), 1.0) * (1.0 if dev > 0 else -1.0)

        raw = 0.7 * A + 0.3 * D + B
        self.sig += self.sig_alpha * (raw - self.sig)

        tgt = max(-1.0, min(1.0, 1.5 * self.sig)) * self.max_pos
        target = int(round(tgt / 5.0)) * 5
        target = max(-self.max_pos, min(self.max_pos, target))

        room = [self.max_pos - pos, self.max_pos + pos]
        orders = []
        spread_ticks = int(round((best_ask - best_bid) / self.tick))

        diff = target - pos
        if diff != 0:
            side = "buy" if diff > 0 else "sell"
            remaining = abs(diff)
            if abs(diff) >= 30 or self.idle >= 2:
                q = min(remaining, self.max_q if abs(diff) >= 30 else 4)
                remaining -= self._add(orders, room, side, "market", q)
            if remaining > 0:
                if side == "buy":
                    px = best_bid + (self.tick if spread_ticks > 2 else 0.0)
                else:
                    px = best_ask - (self.tick if spread_ticks > 2 else 0.0)
                q = min(remaining, self.max_q)
                remaining -= self._add(orders, room, side, "limit", q, px)
                if remaining > 0:
                    px2 = best_bid if side == "buy" else best_ask
                    self._add(orders, room, side, "limit", min(remaining, self.max_q), px2)
        else:
            lean = raw if abs(raw) > 0.05 else 0.0
            if self.idle >= 2:
                if lean != 0.0:
                    side = "buy" if lean > 0 else "sell"
                else:
                    side = "buy" if self.flip > 0 else "sell"
                    self.flip = -self.flip
                filled = self._add(orders, room, side, "market", 2)
                if filled == 0:
                    other = "sell" if side == "buy" else "buy"
                    self._add(orders, room, other, "market", 2)
            else:
                if lean != 0.0:
                    side = "buy" if lean > 0 else "sell"
                    px = best_bid if side == "buy" else best_ask
                    self._add(orders, room, side, "limit", 3, px)

        return orders
