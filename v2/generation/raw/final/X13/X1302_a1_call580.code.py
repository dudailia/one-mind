# Strategy: Slow-horizon contrarian mean reversion that fades the mid price's deviation from a ~200-step EMA (volatility-normalised z-score), ignoring book depth and trade-flow signs, and steps inventory toward a smooth contrarian target with market orders, deep passive fade quotes and a small activity rebalance.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.alpha = 2.0 / 201.0          # slow EMA (~200 steps)
        self.var_alpha = 2.0 / 301.0      # even slower variance estimate
        self.ema = None
        self.var = None
        self.n = 0
        self.last_mid = None
        self.last_pos = None
        self.idle = 0
        self.mid_hist = []
        self.flip = 1

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        mid = obs.get("mid")
        if mid is None or not isinstance(mid, (int, float)) or not math.isfinite(mid) or mid <= 0:
            mid = self.last_mid
        if mid is None:
            return []
        self.last_mid = mid
        pos = int(obs.get("position", 0))

        # idle tracking
        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        # reference price estimate for band
        self.mid_hist.append(mid)
        if len(self.mid_hist) > 300:
            self.mid_hist.pop(0)
        tp = obs.get("trade_prices") or []
        if len(self.mid_hist) >= 20:
            ref = sum(self.mid_hist) / len(self.mid_hist)
        elif tp:
            ref = float(np.mean(tp))
        else:
            ref = mid
        lo_band = ref * 0.956
        hi_band = ref * 1.044

        # slow EMA and normalised deviation
        self.n += 1
        if self.ema is None:
            self.ema = mid
            self.var = (mid * 0.002) ** 2
        dev = mid - self.ema
        self.var = (1 - self.var_alpha) * self.var + self.var_alpha * dev * dev
        self.ema += self.alpha * dev
        sd = max(math.sqrt(self.var), tick)
        z = dev / sd

        warm = min(1.0, self.n / 60.0)
        target = int(round(-self.max_pos * warm * math.tanh(z / 1.6)))
        target = max(-self.max_pos, min(self.max_pos, target))
        gap = target - pos

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        if not best_bid or not math.isfinite(best_bid) or best_bid <= 0:
            best_bid = mid - tick
        if not best_ask or not math.isfinite(best_ask) or best_ask <= 0:
            best_ask = mid + tick
        if best_ask <= best_bid:
            best_ask = best_bid + tick

        orders = []
        buy_room = self.max_pos - pos
        sell_room = self.max_pos + pos

        def add(side, typ, qty, price=None):
            nonlocal buy_room, sell_room
            if len(orders) >= self.max_orders:
                return
            qty = int(min(qty, self.max_qty))
            if side == "buy":
                qty = min(qty, buy_room)
            else:
                qty = min(qty, sell_room)
            if qty <= 0:
                return
            o = {"side": side, "type": typ, "qty": qty}
            if typ == "limit":
                p = min(max(price, lo_band), hi_band)
                o["price"] = self._rp(p)
            orders.append(o)
            if side == "buy":
                buy_room -= qty
            else:
                sell_room -= qty

        traded_market = False
        if abs(gap) >= 3:
            q = min(self.max_qty, int(math.ceil(abs(gap) / 2.0)))
            add("buy" if gap > 0 else "sell", "market", q)
            traded_market = True
        elif abs(gap) >= 1:
            if self.idle >= 2:
                add("buy" if gap > 0 else "sell", "market", abs(gap))
                traded_market = True
            else:
                if gap > 0:
                    add("buy", "limit", abs(gap), best_bid)
                else:
                    add("sell", "limit", abs(gap), best_ask)
        else:
            if self.idle >= 2:
                # small activity rebalance, leaning contrarian, alternating when neutral
                if abs(z) > 0.2:
                    side = "sell" if z > 0 else "buy"
                else:
                    side = "buy" if self.flip > 0 else "sell"
                    self.flip = -self.flip
                if side == "buy" and buy_room <= 0:
                    side = "sell"
                if side == "sell" and sell_room <= 0:
                    side = "buy"
                add(side, "market", 1)
                traded_market = True

        # deep passive fade quotes: provide liquidity against overshoots,
        # sized more heavily on the contrarian side
        spread_ticks = max(1, int(round((best_ask - best_bid) / tick)))
        depth = max(2, spread_ticks)
        lean = math.tanh(z / 1.6)  # >0 price rich -> favour selling
        base = 3
        buy_q = max(1, int(round(base * (1.0 - lean))))
        sell_q = max(1, int(round(base * (1.0 + lean))))
        add("buy", "limit", buy_q, best_bid - depth * tick)
        add("sell", "limit", sell_q, best_ask + depth * tick)
        add("buy", "limit", buy_q + 1, best_bid - 2 * depth * tick)
        add("sell", "limit", sell_q + 1, best_ask + 2 * depth * tick)

        return orders
