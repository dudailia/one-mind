# Strategy: Trade-VWAP gap reverter that targets a position against the z-scored gap between the mid and a recency-weighted, volume-weighted average of recent trade prices, scales down when trade-price dispersion is high, joins inside the spread when it is unusually wide, and adds a slow random target drift so it keeps trading.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.spread_ema = None
        self.gap_var = None
        self.disp_ema = None
        self.noise = 0.0
        self.idle = 0
        self.last_pos = 0
        self.decay = 0.93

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
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if mid <= 0:
            return []
        bb = float(bb) if bb else mid - tick
        ba = float(ba) if ba else mid + tick
        if ba <= bb:
            ba = bb + tick
        spread = max(ba - bb, tick)

        # idle tracking
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # spread regime
        if self.spread_ema is None:
            self.spread_ema = spread
        else:
            self.spread_ema = 0.97 * self.spread_ema + 0.03 * spread
        sp_ratio = spread / max(self.spread_ema, tick)

        # recency-weighted trade VWAP and gap
        tp = np.asarray(obs.get("trade_prices", []) or [], dtype=float)
        tv = np.asarray(obs.get("trade_volumes", []) or [], dtype=float)
        n = min(len(tp), len(tv))
        z = 0.0
        vol_scale = 1.0
        if n >= 5:
            tp = tp[-n:]
            tv = tv[-n:]
            rec = self.decay ** np.arange(n - 1, -1, -1, dtype=float)
            w = (np.abs(tv) + 1e-9) * rec
            vwap = float(np.sum(tp * w) / np.sum(w))
            gap = mid - vwap
            g2 = gap * gap
            if self.gap_var is None:
                self.gap_var = max(g2, (tick * 2) ** 2)
            else:
                self.gap_var = 0.98 * self.gap_var + 0.02 * g2
            sd = math.sqrt(max(self.gap_var, tick * tick * 0.25))
            z = gap / sd

            # trade-price dispersion relative to spread
            k = min(n, 20)
            disp = float(np.std(tp[-k:])) / max(self.spread_ema, tick)
            if self.disp_ema is None:
                self.disp_ema = disp
            else:
                self.disp_ema = 0.97 * self.disp_ema + 0.03 * disp
            rel = disp / max(self.disp_ema, 1e-6)
            vol_scale = 1.0 / (1.0 + 0.6 * max(0.0, rel - 1.0))

        # slow random drift component (OU)
        self.noise = 0.92 * self.noise + 0.25 * float(np.random.randn())
        self.noise = max(-1.5, min(1.5, self.noise))

        target = -0.7 * self.max_pos * math.tanh(z / 1.5) * vol_scale
        target += 0.25 * self.max_pos * math.tanh(self.noise)
        target = int(round(max(-self.max_pos, min(self.max_pos, target))))

        diff = target - pos
        orders = []

        def add(side, typ, qty, price=None):
            qty = int(min(self.max_q, qty))
            if qty <= 0 or len(orders) >= self.max_orders:
                return
            if side == "buy" and pos + qty > self.max_pos:
                qty = self.max_pos - pos
            if side == "sell" and pos - qty < -self.max_pos:
                qty = pos + self.max_pos
            if qty <= 0:
                return
            o = {"side": side, "type": typ, "qty": qty}
            if typ == "limit":
                o["price"] = self._rp(price)
            orders.append(o)

        big = abs(diff) >= 15
        if big or (self.idle >= 2):
            if diff == 0:
                side = "buy" if self.noise > 0 else "sell"
                if pos >= self.max_pos:
                    side = "sell"
                elif pos <= -self.max_pos:
                    side = "buy"
                add(side, "market", 2)
            else:
                side = "buy" if diff > 0 else "sell"
                q = abs(diff) if big else max(2, min(abs(diff), 5))
                add(side, "market", q)
        else:
            wide = sp_ratio > 1.3 and spread >= 2 * tick - 1e-9
            if diff > 0:
                px = bb + tick if wide else bb
                add("buy", "limit", max(1, abs(diff)), px)
                add("sell", "limit", 2, ba + tick)
            elif diff < 0:
                px = ba - tick if wide else ba
                add("sell", "limit", max(1, abs(diff)), px)
                add("buy", "limit", 2, bb - tick)
            else:
                add("buy", "limit", 2, bb)
                add("sell", "limit", 2, ba)

        return orders
