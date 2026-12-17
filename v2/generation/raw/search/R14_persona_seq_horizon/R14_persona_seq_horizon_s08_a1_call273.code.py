# Strategy: Weekend-punter breakout gambler that buys a fresh short-window price high only when unsigned traded volume suddenly surges far above its own baseline, piles in hard and lets the winner ride behind a wide volatility trailing stop, tops up while the volume buzz stays hot, slowly sells out as the buzz fades, dumps everything when the stop breaks, and in between spikes punts small long-only "lottery tickets" on volume upticks.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.prev_p = []
        self.prev_v = []
        self.vf = None
        self.vs = None
        self.sig = None
        self.pema = None
        self.last_mid = None
        self.mids = []
        self.nsteps_seen = 0
        self.state = "flat"
        self.entry = 0.0
        self.peak = 0.0
        self.held = 0
        self.dumping = False
        self.spike_mem = 0

    def _new_trades(self, cur_p, cur_v):
        n = len(self.prev_p)
        m = len(cur_p)
        if n == 0:
            return []
        for k in range(0, n + 1):
            ov = n - k
            if ov > m:
                continue
            if self.prev_p[k:] == cur_p[:ov] and self.prev_v[k:] == cur_v[:ov]:
                return cur_v[ov:]
        return cur_v

    def _rp(self, x):
        return round(round(x / self.tick) * self.tick, 2)

    def _buy(self, orders, qty, px, pos):
        room = self.maxp - pos
        qty = min(qty, room)
        while qty > 0 and len(orders) < self.maxo:
            q = min(qty, self.maxq)
            orders.append({"side": "buy", "type": "limit", "price": self._rp(px), "qty": int(q)})
            qty -= q
            pos += q
        return pos

    def _sell(self, orders, qty, px, pos, market=False):
        qty = min(qty, max(pos, 0))
        while qty > 0 and len(orders) < self.maxo:
            q = min(qty, self.maxq)
            if market:
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
            else:
                orders.append({"side": "sell", "type": "limit", "price": self._rp(px), "qty": int(q)})
            qty -= q
            pos -= q
        return pos

    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            mid = float(obs.get("mid", 0.0) or 0.0)
            pos = int(obs.get("position", 0) or 0)
            cur_p = list(obs.get("trade_prices", []) or [])
            cur_v = list(obs.get("trade_volumes", []) or [])
            ba = obs.get("best_ask")
            bb = obs.get("best_bid")
            if mid is None or not math.isfinite(mid) or mid <= 0:
                if cur_p:
                    mid = float(cur_p[-1])
                else:
                    return orders
            ask = float(ba) if (ba is not None and math.isfinite(float(ba)) and float(ba) > 0) else mid + self.tick
            bid = float(bb) if (bb is not None and math.isfinite(float(bb)) and float(bb) > 0) else mid - self.tick

            # --- volume per step (unsigned) ---
            new = self._new_trades(cur_p, cur_v)
            V = float(sum(abs(float(x)) for x in new))
            self.prev_p = cur_p
            self.prev_v = cur_v
            if self.vf is None:
                self.vf = V
                self.vs = max(V, 1.0)
            else:
                self.vf = 0.3 * V + 0.7 * self.vf
                self.vs = 0.03 * V + 0.97 * self.vs
            r = self.vf / (self.vs + 1e-9)

            # --- volatility & price ema ---
            if self.last_mid is not None:
                d = abs(mid - self.last_mid)
                self.sig = d if self.sig is None else 0.05 * d + 0.95 * self.sig
            self.last_mid = mid
            self.pema = mid if self.pema is None else 0.1 * mid + 0.9 * self.pema
            sig = max(self.sig if self.sig is not None else 2 * self.tick, 2 * self.tick)

            prior = self.mids[-30:]
            self.mids.append(mid)
            if len(self.mids) > 200:
                self.mids = self.mids[-200:]
            self.nsteps_seen += 1

            if r > 2.0 and V > 0:
                self.spike_mem = 3
            elif self.spike_mem > 0:
                self.spike_mem -= 1

            warm = self.nsteps_seen > 25 and len(prior) >= 20
            breakout = warm and mid > max(prior)

            buy_px = ask + self.tick
            sell_px = bid - self.tick

            # --- emergency dump in progress ---
            if self.dumping:
                if pos > 0:
                    self._sell(orders, pos, sell_px, pos, market=True)
                    return orders
                self.dumping = False
                self.state = "flat"

            if pos < 0:
                self._buy(orders, -pos, buy_px, pos)
                return orders

            if self.state == "ride":
                if pos <= 0 and self.held > 0:
                    self.state = "flat"
                else:
                    self.held += 1
                    self.peak = max(self.peak, mid)
                    trail = self.peak - 6.0 * sig
                    hard = self.entry - 4.0 * sig
                    if mid < max(trail, hard) and self.held >= 2:
                        self.dumping = True
                        self._sell(orders, pos, sell_px, pos, market=True)
                        return orders
                    if r > 1.3 and mid >= self.peak - sig and pos < self.maxp:
                        self._buy(orders, 20 if r > 2.0 else 10, buy_px, pos)
                    elif r < 0.8 and pos > 0:
                        self._sell(orders, 5, sell_px, pos)
                    elif self.held > 45 and mid < self.peak - 2.0 * sig and pos > 0:
                        self._sell(orders, 10, sell_px, pos)
                    elif new and float(new[-1]) > 0 and mid >= self.peak and pos < self.maxp:
                        self._buy(orders, 5, buy_px, pos)
                    elif pos > 0 and mid < self.pema - sig:
                        self._sell(orders, 5, sell_px, pos)
                    return orders

            # --- flat / ticket mode ---
            if breakout and (r > 2.0 or (self.spike_mem > 0 and r > 1.5)):
                self.state = "ride"
                self.entry = mid
                self.peak = mid
                self.held = 0
                self._buy(orders, 40, buy_px, pos)
                return orders

            if warm:
                if r > 1.3 and mid > self.pema and pos < 20:
                    self._buy(orders, 5, buy_px, pos)
                elif pos > 0 and (r < 0.9 or mid < self.pema - sig):
                    self._sell(orders, 5, sell_px, pos)
        except Exception:
            return []
        return orders
