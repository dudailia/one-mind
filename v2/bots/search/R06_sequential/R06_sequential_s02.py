# Strategy: Slow contrarian mean-reversion that fades the mid's deviation from a long EWMA fair value (volatility-normalized z-score from prices only, ignoring book depth and trade flow), sizing a target inventory against the move, working toward it with passive quotes and small market orders, and forcing a small trade if position has been unchanged for two steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        # Long timescale fair value (half-life ~120 steps)
        self.alpha = 1.0 - math.exp(math.log(0.5) / 120.0)
        # Volatility of deviation (half-life ~200 steps)
        self.valpha = 1.0 - math.exp(math.log(0.5) / 200.0)
        self.ema = None
        self.var = None
        self.last_pos = 0
        self.idle = 0
        self.force_dir = 1
        self.warmup = 30
        self.n = 0
        # Per-tick order building state
        self.cur_orders = []
        self.cur_n_orders = 0
        self.cur_buy_room = 0
        self.cur_sell_room = 0

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _add(self, side, typ, qty, price=None):
        qty = int(min(qty, self.max_qty))
        if side == "buy":
            qty = min(qty, self.cur_buy_room)
        else:
            qty = min(qty, self.cur_sell_room)
        if qty <= 0 or self.cur_n_orders >= self.max_orders:
            return False
        o = {"side": side, "type": typ, "qty": int(qty)}
        if typ == "limit":
            if price is None:
                return False
            px = self._rp(price)
            if px <= 0:
                return False
            o["price"] = float(px)
        self.cur_orders.append(o)
        self.cur_n_orders += 1
        if side == "buy":
            self.cur_buy_room -= qty
        else:
            self.cur_sell_room -= qty
        return True

    def on_tick(self, obs: dict) -> list:
        self.cur_orders = []
        self.cur_n_orders = 0
        try:
            pos = int(obs.get("position", 0))
            bids = obs.get("bids") or []
            asks = obs.get("asks") or []
            bb = obs.get("best_bid")
            ba = obs.get("best_ask")
            mid = obs.get("mid")

            if bb is None or not np.isfinite(bb):
                bb = bids[0][0] if bids else None
            if ba is None or not np.isfinite(ba):
                ba = asks[0][0] if asks else None
            if mid is None or not np.isfinite(mid):
                if bb is not None and ba is not None:
                    mid = 0.5 * (bb + ba)
                else:
                    tp = obs.get("trade_prices") or []
                    mid = tp[-1] if tp else None
            if mid is None or not np.isfinite(mid) or mid <= 0:
                return []
            if bb is None or ba is None or bb >= ba:
                bb = mid - self.tick
                ba = mid + self.tick
            bb = float(bb)
            ba = float(ba)
            mid = float(mid)

            # Track activity
            if pos != self.last_pos:
                self.idle = 0
            else:
                self.idle += 1
            self.last_pos = pos

            # Update fair value and deviation volatility
            self.n += 1
            if self.ema is None:
                self.ema = mid
                self.var = (mid * 0.001) ** 2
            dev = mid - self.ema
            self.var = (1 - self.valpha) * self.var + self.valpha * dev * dev
            self.ema = (1 - self.alpha) * self.ema + self.alpha * mid
            sd = math.sqrt(max(self.var, (self.tick * 0.5) ** 2))
            z = dev / sd

            # Contrarian target: fade deviation from long-run value
            if self.n < self.warmup:
                target = 0
            else:
                s = math.tanh(z / 1.5)
                target = int(round(-s * 0.9 * self.max_pos))
            target = max(-self.max_pos, min(self.max_pos, target))
            gap = target - pos

            self.cur_buy_room = self.max_pos - pos
            self.cur_sell_room = self.max_pos + pos

            spread = ba - bb

            # Large gap: take liquidity, but in modest clips
            if abs(gap) >= 25:
                side = "buy" if gap > 0 else "sell"
                q = min(abs(gap) - 10, self.max_qty)
                self._add(side, "market", q)
                rem = abs(gap) - q
                if rem > 0:
                    px = bb if side == "buy" else ba
                    self._add(side, "limit", min(rem, self.max_qty), px)
            elif self.idle >= 2:
                # Forced activity: small market order toward target, or alternate when at target
                if gap != 0:
                    d = 1 if gap > 0 else -1
                else:
                    d = self.force_dir
                    self.force_dir = -self.force_dir
                if d > 0 and self.cur_buy_room <= 0:
                    d = -1
                if d < 0 and self.cur_sell_room <= 0:
                    d = 1
                self._add("buy" if d > 0 else "sell", "market", max(1, min(abs(gap), 3)))

            # Passive working of the gap: improve the touch if spread allows
            if gap > 0:
                px = bb + self.tick if spread > 2 * self.tick + 1e-9 else bb
                self._add("buy", "limit", min(abs(gap), self.max_qty), px)
            elif gap < 0:
                px = ba - self.tick if spread > 2 * self.tick + 1e-9 else ba
                self._add("sell", "limit", min(abs(gap), self.max_qty), px)

            # Two-sided small quotes skewed by target: earn spread, keep turnover
            base = 3
            buy_q = base + (2 if gap > 0 else 0)
            sell_q = base + (2 if gap < 0 else 0)
            bpx = bb if gap >= 0 else bb - self.tick
            apx = ba if gap <= 0 else ba + self.tick
            self._add("buy", "limit", buy_q, bpx)
            self._add("sell", "limit", sell_q, apx)

            # Deep contrarian layer: if price stretches further, catch it
            if self.n >= self.warmup:
                if z > 1.0:
                    self._add("sell", "limit", 4, ba + 2 * self.tick)
                elif z < -1.0:
                    self._add("buy", "limit", 4, bb - 2 * self.tick)

        except Exception:
            return []
        return list(self.cur_orders)
