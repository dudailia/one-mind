# Strategy: Very-short-horizon liquidity-shock fader that detects abrupt 3-step price jumps and bursts of one-sided aggressive flow, then leans against them with a quickly decaying contrarian target worked mostly through passive quotes inside the spread, adding extra liquidity when the spread blows out.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_trades = None
        self.prev_pos = 0
        self.idle = 0
        self.mids = []
        self.vol = None
        self.abs_flow = 1.0
        self.spread_avg = None
        self.ref = None
        self.target = 0.0
        self.last_shock_sign = 0
        self.decay = 0.88

    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _count_new(self, prev, cur):
        if prev is None:
            return 0
        n_prev = len(prev)
        n_cur = len(cur)
        for k in range(n_prev + 1):
            m = n_prev - k
            if m == 0:
                return n_cur
            if m <= n_cur and prev[k:] == cur[:m]:
                return n_cur - m
        return n_cur

    def _add(self, orders, room, band, side, typ, qty, price=None):
        if len(orders) >= self.max_orders:
            return
        qty = int(min(qty, self.max_q))
        if side == "buy":
            qty = min(qty, room[0])
        else:
            qty = min(qty, room[1])
        if qty <= 0:
            return
        o = {"side": side, "type": typ, "qty": int(qty)}
        if typ == "limit":
            if price is None:
                return
            price = min(max(price, band[0]), band[1])
            o["price"] = float(self._rt(price))
        orders.append(o)
        if side == "buy":
            room[0] -= qty
        else:
            room[1] -= qty

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        tick = self.tick
        tps = list(obs.get("trade_prices", []) or [])
        tvs = list(obs.get("trade_volumes", []) or [])
        pos = int(obs.get("position", 0))

        mid = obs.get("mid", None)
        if mid is None or not np.isfinite(mid) or mid <= 0:
            if tps:
                mid = float(tps[-1])
            elif self.mids:
                mid = self.mids[-1]
            else:
                return []
        mid = float(mid)

        bb = obs.get("best_bid", None)
        ba = obs.get("best_ask", None)
        if bb is None or not np.isfinite(bb) or bb <= 0:
            bb = mid - tick
        if ba is None or not np.isfinite(ba) or ba <= 0 or ba <= bb:
            ba = max(mid + tick, bb + tick)
        bb = float(bb)
        ba = float(ba)
        spread = ba - bb

        # --- new trade detection ---
        cur = list(zip(tps, tvs))
        n_new = self._count_new(self.prev_trades, cur)
        self.prev_trades = cur
        new_vols = [v for _, v in cur[len(cur) - n_new:]] if n_new > 0 else []
        new_prices = [p for p, _ in cur[len(cur) - n_new:]] if n_new > 0 else []
        flow = float(sum(new_vols)) if new_vols else 0.0

        # reference price estimate for the band
        if self.ref is None:
            self.ref = float(np.mean(tps)) if tps else mid
        for p in new_prices:
            self.ref += (float(p) - self.ref) / 300.0

        # --- running stats ---
        if self.mids:
            d = abs(mid - self.mids[-1])
            if self.vol is None:
                self.vol = max(d, tick)
            else:
                self.vol = 0.95 * self.vol + 0.05 * max(d, 0.25 * tick)
        self.mids.append(mid)
        if len(self.mids) > 30:
            self.mids = self.mids[-30:]
        self.abs_flow = 0.93 * self.abs_flow + 0.07 * max(abs(flow), 0.5)
        if self.spread_avg is None:
            self.spread_avg = max(spread, tick)
        else:
            self.spread_avg = 0.97 * self.spread_avg + 0.03 * max(spread, tick)

        vol = self.vol if self.vol is not None else tick

        # --- shock signal: fast price jump + flow burst ---
        if len(self.mids) >= 4:
            ret3 = mid - self.mids[-4]
        else:
            ret3 = 0.0
        z_ret = ret3 / (vol * math.sqrt(3.0) + 1e-9)
        z_flow = flow / (self.abs_flow * 2.0 + 1e-9)
        shock = 0.6 * z_ret + 0.4 * z_flow
        shock = max(-4.0, min(4.0, shock))

        self.target *= self.decay
        if abs(shock) > 1.0:
            sgn = 1.0 if shock > 0 else -1.0
            self.target -= sgn * (abs(shock) - 1.0) * 16.0
            self.last_shock_sign = int(sgn)
        lim = 0.8 * self.max_pos
        self.target = max(-lim, min(lim, self.target))

        gap = self.target - pos

        # --- idle tracking ---
        if pos == self.prev_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.prev_pos = pos

        orders = []
        room = [self.max_pos - pos, self.max_pos + pos]
        band = (self.ref * 0.955, self.ref * 1.045)

        # --- aggressive catch-up for large gaps ---
        if abs(gap) >= 25:
            q = int(min(self.max_q, abs(gap) // 2))
            self._add(orders, room, band, "buy" if gap > 0 else "sell", "market", q)
        elif self.idle >= 2:
            # forced small trade to stay active
            if abs(gap) >= 1:
                d = 1 if gap > 0 else -1
            elif pos != 0:
                d = -1 if pos > 0 else 1
            elif self.last_shock_sign != 0:
                d = -self.last_shock_sign
            else:
                d = 1 if np.random.rand() < 0.5 else -1
            self._add(orders, room, band, "buy" if d > 0 else "sell", "market", 2)

        # --- passive quoting ---
        wide = spread > 1.8 * self.spread_avg and spread >= 3 * tick
        base = 5 if wide else 3
        if spread > 2.5 * tick:
            bid1 = bb + tick
            ask1 = ba - tick
        else:
            bid1 = bb
            ask1 = ba
        if bid1 >= ask1:
            bid1, ask1 = bb, ba

        bid_q = base + max(0.0, gap) * 0.35
        ask_q = base + max(0.0, -gap) * 0.35
        if pos > 0.6 * self.max_pos:
            bid_q *= 0.3
        if pos < -0.6 * self.max_pos:
            ask_q *= 0.3

        self._add(orders, room, band, "buy", "limit", int(round(bid_q)), bid1)
        self._add(orders, room, band, "sell", "limit", int(round(ask_q)), ask1)

        # second layer deeper to catch overshoots
        deep = max(2, int(round(vol / tick)) + 1)
        self._add(orders, room, band, "buy", "limit", max(1, int(round(bid_q * 0.6))), bb - deep * tick)
        self._add(orders, room, band, "sell", "limit", max(1, int(round(ask_q * 0.6))), ba + deep * tick)

        # extra liquidity in a spread blowout
        if wide:
            m = self._rt(mid)
            self._add(orders, room, band, "buy", "limit", 3, min(m - tick, ask1 - tick))
            self._add(orders, room, band, "sell", "limit", 3, max(m + tick, bid1 + tick))

        return orders
