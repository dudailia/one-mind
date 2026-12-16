# Strategy: Direction-neutral volatility-scaled market maker (Avellaneda-Stoikov style) that quotes two-sided layered limits around an inventory-shifted reservation price, widens or tightens its quotes based on the spread regime and realized volatility, and uses small market orders only to unwind inventory or to break idle streaks.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.spreads = []
        self.last_pos = 0
        self.idle = 0
        self.alt = 1
        self.hist_len = 200
        self.cur_orders = []
        self.buy_cap = 0
        self.sell_cap = 0

    def _rd(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _add(self, side, typ, qty, price=None):
        if len(self.cur_orders) >= self.max_orders:
            return
        qty = int(min(qty, self.max_qty))
        if side == "buy":
            qty = min(qty, self.buy_cap)
        else:
            qty = min(qty, self.sell_cap)
        if qty <= 0:
            return
        o = {"side": side, "type": typ, "qty": int(qty)}
        if typ == "limit":
            if price is None or not math.isfinite(price) or price <= 0:
                return
            o["price"] = float(price)
        self.cur_orders.append(o)
        if side == "buy":
            self.buy_cap -= qty
        else:
            self.sell_cap -= qty

    def on_tick(self, obs: dict) -> list:
        self.cur_orders = []
        try:
            tick = self.tick
            mid = float(obs.get("mid", 0.0) or 0.0)
            bids = obs.get("bids") or []
            asks = obs.get("asks") or []
            bb = obs.get("best_bid")
            ba = obs.get("best_ask")
            if bb is None or not math.isfinite(bb) or not (bb > 0):
                bb = bids[0][0] if bids else (mid - tick if mid > 0 else None)
            if ba is None or not math.isfinite(ba) or not (ba > 0):
                ba = asks[0][0] if asks else (mid + tick if mid > 0 else None)
            if (not math.isfinite(mid) or mid <= 0) and bb is not None and ba is not None:
                mid = 0.5 * (bb + ba)
            if bb is None or ba is None or not math.isfinite(mid) or mid <= 0:
                return []
            bb = float(bb)
            ba = float(ba)
            if ba <= bb:
                ba = bb + tick
            spread = max(tick, ba - bb)
            q = int(obs.get("position", 0) or 0)

            # history
            self.mids.append(mid)
            self.spreads.append(spread)
            if len(self.mids) > self.hist_len:
                self.mids = self.mids[-self.hist_len:]
                self.spreads = self.spreads[-self.hist_len:]

            # realized volatility per step (price units)
            if len(self.mids) >= 5:
                arr = np.asarray(self.mids[-100:], dtype=float)
                d = np.diff(arr)
                sigma = float(np.std(d)) if d.size > 1 else tick
            else:
                sigma = tick
            if not math.isfinite(sigma):
                sigma = tick
            sigma = max(sigma, 0.5 * tick)
            spread_med = float(np.median(self.spreads[-100:])) if self.spreads else spread
            if not math.isfinite(spread_med):
                spread_med = spread
            spread_med = max(spread_med, tick)

            # fill / idle tracking
            if q != self.last_pos:
                self.idle = 0
            else:
                self.idle += 1
            self.last_pos = q

            frac = q / float(self.max_pos)

            # reservation price shifted against inventory (direction-neutral)
            risk = 0.5 * spread_med + 2.0 * sigma * math.sqrt(10.0)
            r = mid - frac * risk

            # half-width from spread regime and volatility
            h = max(tick, 0.5 * max(spread_med, 1.5 * sigma))
            if spread > 1.5 * spread_med:
                h = max(tick, 0.6 * h)  # spread blew out: step inside to capture
            elif spread <= tick + 1e-9:
                h = max(h, tick)

            self.buy_cap = self.max_pos - q
            self.sell_cap = self.max_pos + q

            # inventory unwind / idle breaker via market orders
            if abs(q) > 70:
                self._add("sell" if q > 0 else "buy", "market", 5)
            elif self.idle >= 2:
                if abs(q) > 10:
                    side = "sell" if q > 0 else "buy"
                else:
                    side = "buy" if self.alt > 0 else "sell"
                    self.alt = -self.alt
                self._add(side, "market", 2)
                self.idle = 0

            # passive layered quotes
            bid1 = math.floor((r - h) / tick + 1e-9) * tick
            ask1 = math.ceil((r + h) / tick - 1e-9) * tick
            bid1 = min(bid1, ba - tick)
            ask1 = max(ask1, bb + tick)
            # don't sit too far behind the touch
            if frac < 0.5:
                bid1 = max(bid1, bb - 3 * tick)
            if frac > -0.5:
                ask1 = min(ask1, ba + 3 * tick)
            if ask1 <= bid1:
                ask1 = bid1 + tick

            base = 5
            bsz1 = max(1, int(round(base * (1.0 - frac))))
            asz1 = max(1, int(round(base * (1.0 + frac))))
            gap = max(tick, h)
            bid2 = bid1 - gap
            ask2 = ask1 + gap
            bsz2 = max(1, int(round(3 * (1.0 - frac))))
            asz2 = max(1, int(round(3 * (1.0 + frac))))

            self._add("buy", "limit", bsz1, self._rd(bid1))
            self._add("sell", "limit", asz1, self._rd(ask1))
            self._add("buy", "limit", bsz2, self._rd(bid2))
            self._add("sell", "limit", asz2, self._rd(ask2))
        except Exception:
            return []
        return list(self.cur_orders)
