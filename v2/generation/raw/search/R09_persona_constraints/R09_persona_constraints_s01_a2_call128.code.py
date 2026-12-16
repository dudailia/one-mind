# Strategy: A patient, long-only retiree who keeps a small base holding, buys in small lots only when the smoothed price sits well below its long-run (300-step) average, posts bids below the market, scales out for modest profits as price recovers, cuts losses early, and trims and rebuys single shares to stay active.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.hist = []
        self.hist_cap = 600
        self.long_win = 300
        self.ema = None
        self.ema_alpha = 2.0 / 21.0
        self.in_dip = False
        self.cooldown_until = -1
        self.avg_cost = 0.0
        self.last_pos = 0
        self.last_change = 0
        self.base_hold = 5
        self.pos_cap = min(60, self.max_pos)
        self.last_mid = None

    def _rd(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _rd_down(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, 2)

    def _rd_up(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        step = int(obs.get("step", 0))
        mid = obs.get("mid", None)
        if mid is None or not np.isfinite(mid) or mid <= 0:
            if self.last_mid is None:
                return []
            mid = self.last_mid
        mid = float(mid)
        self.last_mid = mid
        pos = int(obs.get("position", 0))

        # Track an approximate cost basis and the last time position changed
        delta = pos - self.last_pos
        if delta != 0:
            self.last_change = step
            if pos <= 0:
                self.avg_cost = 0.0
            elif delta > 0 and self.last_pos >= 0:
                self.avg_cost = (self.avg_cost * self.last_pos + mid * delta) / pos
            elif self.last_pos <= 0 < pos:
                self.avg_cost = mid
        self.last_pos = pos

        # Long-run price history
        self.hist.append(mid)
        if len(self.hist) > self.hist_cap:
            del self.hist[: len(self.hist) - self.hist_cap]
        if self.ema is None:
            self.ema = mid
        else:
            self.ema += self.ema_alpha * (mid - self.ema)

        n = len(self.hist)
        window = np.asarray(self.hist[-self.long_win:], dtype=float)
        mean = float(window.mean())
        std = float(window.std()) if n >= 2 else 0.0
        std = max(std, mid * 0.002, self.tick)
        z = (self.ema - mean) / std if n >= 30 else 0.0

        ref = mean
        band_lo = ref * 0.955
        band_hi = ref * 1.045

        best_bid = obs.get("best_bid", None)
        best_ask = obs.get("best_ask", None)
        if best_bid is None or not np.isfinite(best_bid) or best_bid <= 0:
            best_bid = mid - self.tick
        if best_ask is None or not np.isfinite(best_ask) or best_ask <= 0:
            best_ask = mid + self.tick
        best_bid = float(best_bid)
        best_ask = float(best_ask)

        base = self.base_hold
        pcap = self.pos_cap

        # Regime: only interested when price has come down to "my price"
        if (not self.in_dip) and step >= self.cooldown_until and n >= 60 and z < -0.7:
            self.in_dip = True
        if self.in_dip:
            if z > 0.25:
                self.in_dip = False
            elif pos > base and self.avg_cost > 0 and mid >= self.avg_cost * 1.012:
                # modest profit taken, step back and wait
                self.in_dip = False
                self.cooldown_until = step + 50
            elif pos > base and self.avg_cost > 0 and mid <= self.avg_cost * 0.96:
                # cannot afford a big loss
                self.in_dip = False
                self.cooldown_until = step + 150

        target = base
        if self.in_dip:
            add = int(round((-z - 0.3) * 25))
            add = max(0, min(add, pcap - base))
            target = base + add
        target = max(0, min(target, pcap))

        orders = []
        diff = target - pos
        idle = step - self.last_change
        pending_buy = 0

        def clip_price(p):
            return min(max(p, band_lo), band_hi)

        def add_order(side, price, qty):
            if qty <= 0 or len(orders) >= self.max_orders:
                return
            qty = int(min(qty, self.max_q))
            if side == "buy":
                price = self._rd_down(clip_price(price))
            else:
                price = self._rd_up(clip_price(price))
            if price <= 0:
                return
            orders.append({"side": side, "type": "limit", "price": price, "qty": qty})

        if diff > 0:
            q = min(diff, self.max_q)
            cross_q = min(q, 2) if idle >= 2 else 0
            passive_q = min(q - cross_q, 3)
            if cross_q > 0:
                add_order("buy", best_ask, cross_q)
                pending_buy += cross_q
            if passive_q > 0:
                add_order("buy", best_bid, passive_q)
                pending_buy += passive_q
        elif diff < 0:
            q = min(-diff, self.max_q)
            cross_q = min(q, 2) if idle >= 2 else 0
            passive_q = min(q - cross_q, 3)
            if cross_q > 0:
                add_order("sell", best_bid, cross_q)
            if passive_q > 0:
                add_order("sell", best_ask, passive_q)
        else:
            if idle >= 2:
                # trim a share for a small gain, or add one back
                if pos >= 2:
                    add_order("sell", best_bid, 1)
                else:
                    add_order("buy", best_ask, 1)
                    pending_buy += 1

        # Patient bids well below the market while price is low
        if self.in_dip and diff >= 0:
            for frac in (0.005, 0.01):
                if pos + pending_buy + 1 > pcap:
                    break
                add_order("buy", mid * (1.0 - frac), 1)
                pending_buy += 1

        return orders
