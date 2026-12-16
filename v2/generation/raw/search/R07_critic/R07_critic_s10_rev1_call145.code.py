# Strategy: Trade-size segmentation trader that splits each new tape print into "block" versus "retail" trades by an adaptive size threshold, follows the decayed signed flow of large blocks while fading the decayed signed flow of small retail prints, ignores price trends entirely, and steers inventory with skewed touch quotes, market orders for big gaps and small forced trades when idle.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_tr = None
        # trade-size statistics
        self.size_mu = None
        self.size_var = None
        # segmented flows
        self.L = 0.0
        self.S = 0.0
        self.L2 = 1e-6
        self.S2 = 1e-6
        self.n = 0
        self.last_pos = 0
        self.idle = 0
        self.prev_sig = 0.0

    def _clip(self, v, lo, hi):
        return lo if v < lo else (hi if v > hi else v)

    def _new_trades(self, prices, vols):
        n = min(len(prices), len(vols))
        cur = [(float(prices[i]), float(vols[i])) for i in range(n)]
        prev = self.prev_tr
        self.prev_tr = cur
        if prev is None:
            return cur, True
        m = len(prev)
        for s in range(0, m + 1):
            overlap = m - s
            if overlap > n:
                continue
            if overlap == 0:
                return cur, False
            k = min(overlap, 8)
            if cur[overlap - k:overlap] == prev[m - k:]:
                return cur[overlap:], False
        return cur, False

    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            mid = float(obs.get("mid", 0.0))
            if not mid or not math.isfinite(mid):
                return orders
            bb = obs.get("best_bid")
            ba = obs.get("best_ask")
            bb = float(bb) if bb and math.isfinite(float(bb)) and bb > 0 else mid - self.tick
            ba = float(ba) if ba and math.isfinite(float(ba)) and ba > 0 else mid + self.tick
            if ba <= bb:
                ba = bb + self.tick
            spread = ba - bb
            pos = int(obs.get("position", 0))
            self.n += 1

            new, first = self._new_trades(obs.get("trade_prices", []) or [],
                                          obs.get("trade_volumes", []) or [])

            # update size statistics and classify prints
            big_flow = 0.0
            small_flow = 0.0
            for _, v in new:
                a = abs(v)
                if a <= 0 or not math.isfinite(a):
                    continue
                if self.size_mu is None:
                    self.size_mu = a
                    self.size_var = (0.5 * a) ** 2
                    continue
                sd = math.sqrt(max(self.size_var, 1e-12))
                thr = max(self.size_mu + 0.8 * sd, 1.4 * self.size_mu)
                if not first:
                    if a >= thr:
                        big_flow += v
                    else:
                        small_flow += v
                d = a - self.size_mu
                self.size_mu += 0.02 * d
                self.size_var = 0.98 * self.size_var + 0.02 * d * d

            # decayed segmented flows (blocks: slower memory, retail: faster)
            self.L = 0.94 * self.L + big_flow
            self.S = 0.80 * self.S + small_flow
            self.L2 = 0.99 * self.L2 + 0.01 * self.L * self.L
            self.S2 = 0.99 * self.S2 + 0.01 * self.S * self.S
            zL = self.L / math.sqrt(max(self.L2, 1e-9))
            zS = self.S / math.sqrt(max(self.S2, 1e-9))

            if pos != self.last_pos:
                self.idle = 0
            else:
                self.idle += 1
            self.last_pos = pos

            if self.n < 20:
                sig = 0.0
            else:
                raw = 0.6 * math.tanh(zL / 1.5) - 0.4 * math.tanh(zS / 1.5)
                sig = 0.7 * self.prev_sig + 0.3 * raw
            self.prev_sig = sig
            target = int(round(self.max_pos * 0.95 * self._clip(sig, -1.0, 1.0)))
            target = int(self._clip(target, -self.max_pos, self.max_pos))
            gap = target - pos

            ticks = int(round(spread / self.tick))
            improve = self.tick if ticks >= 3 else 0.0
            bid_px = round(bb + improve, 2)
            ask_px = round(ba - improve, 2)
            if ask_px <= bid_px:
                bid_px, ask_px = round(bb, 2), round(ba, 2)

            n_orders = 0
            if abs(gap) >= 12:
                q = int(max(1, min(self.max_qty, abs(gap) // 2 + 1)))
                side = "buy" if gap > 0 else "sell"
                orders.append({"side": side, "type": "market", "qty": q})
                n_orders += 1
                gap -= q if gap > 0 else -q
            elif self.idle >= 2:
                if gap != 0:
                    side = "buy" if gap > 0 else "sell"
                    q = max(1, min(3, abs(gap)))
                else:
                    want_buy = sig >= 0
                    if pos >= self.max_pos:
                        want_buy = False
                    elif pos <= -self.max_pos:
                        want_buy = True
                    side = "buy" if want_buy else "sell"
                    q = 1
                orders.append({"side": side, "type": "market", "qty": q})
                n_orders += 1
                gap -= q if side == "buy" else -q

            base = 2
            buy_q = int(self._clip(base + max(0, gap), 0, self.max_qty))
            sell_q = int(self._clip(base + max(0, -gap), 0, self.max_qty))
            if pos + buy_q > self.max_pos:
                buy_q = max(0, self.max_pos - pos)
            if pos - sell_q < -self.max_pos:
                sell_q = max(0, self.max_pos + pos)

            if buy_q > 0 and n_orders < self.max_orders:
                orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": buy_q})
                n_orders += 1
            if sell_q > 0 and n_orders < self.max_orders:
                orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": sell_q})
                n_orders += 1

            if abs(gap) >= 6 and n_orders < self.max_orders:
                extra = int(min(self.max_qty, abs(gap) - base))
                if extra > 0:
                    if gap > 0 and pos + buy_q + extra <= self.max_pos:
                        orders.append({"side": "buy", "type": "limit",
                                       "price": round(bid_px - self.tick, 2), "qty": extra})
                    elif gap < 0 and pos - sell_q - extra >= -self.max_pos:
                        orders.append({"side": "sell", "type": "limit",
                                       "price": round(ask_px + self.tick, 2), "qty": extra})
        except Exception:
            return []
        return orders
