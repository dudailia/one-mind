# Strategy: Block-print footprint trader that detects unusually large individual trades relative to the rolling trade-size distribution, follows their direction with a decaying impulse, and reverses the bet if the price fails to confirm the block within 5 steps (absorption), stepping its position toward a tanh-scaled target.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_trades = []
        self.sizes = []
        self.impulse = 0.0
        self.decay = 0.5 ** (1.0 / 20.0)
        self.pending = []
        self.absimp_ema = 1.0
        self.last_pos = None
        self.idle = 0
        self.prev_mid = None
        self.prev_bid = None
        self.prev_ask = None

    def _count_new(self, cur):
        old = self.prev_trades
        if not old:
            return len(cur)
        L = len(old)
        for s in range(L + 1):
            m = L - s
            if m <= len(cur) and old[s:] == cur[:m]:
                return len(cur) - m
        return len(cur)

    def _clip_qty(self, side, qty, pos):
        if side == "buy":
            room = self.max_pos - pos
        else:
            room = self.max_pos + pos
        return int(max(0, min(qty, self.max_q, room)))

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        mid = obs.get("mid", None)
        bb = obs.get("best_bid", None)
        ba = obs.get("best_ask", None)
        if mid is None or not np.isfinite(mid) or mid <= 0:
            mid = self.prev_mid
        if mid is None:
            return []
        if bb is None or not np.isfinite(bb) or bb <= 0:
            bb = mid - self.tick
        if ba is None or not np.isfinite(ba) or ba <= 0:
            ba = mid + self.tick
        tick = self.tick

        prices = obs.get("trade_prices", []) or []
        vols = obs.get("trade_volumes", []) or []
        n = min(len(prices), len(vols))
        cur = [(float(prices[i]), float(vols[i])) for i in range(len(prices) - n, len(prices))] if n else []
        n_new = self._count_new(cur)

        # decay existing impulse
        self.impulse *= self.decay

        entry_mid = self.prev_mid if self.prev_mid is not None else mid
        new_trades = cur[len(cur) - n_new:] if n_new > 0 else []
        if len(self.sizes) >= 30 and new_trades:
            arr = np.asarray(self.sizes, dtype=float)
            thr = float(np.percentile(arr, 85))
            med = float(np.median(arr))
        else:
            thr = None
            med = None
        for p, v in new_trades:
            a = abs(v)
            if a <= 0:
                continue
            if thr is not None and a > thr and a > med:
                sgn = 1.0 if v > 0 else -1.0
                w = math.sqrt(a / max(med, 1e-9))
                # sweeping print (traded through the prior touch) is more informative
                if sgn > 0 and self.prev_ask is not None and p > self.prev_ask + tick * 0.5:
                    w *= 1.5
                elif sgn < 0 and self.prev_bid is not None and p < self.prev_bid - tick * 0.5:
                    w *= 1.5
                w = min(w, 4.0)
                self.impulse += sgn * w
                self.pending.append((step + 5, sgn, w, entry_mid))
            self.sizes.append(a)
        if len(self.sizes) > 500:
            self.sizes = self.sizes[-500:]

        # confirmation / absorption check
        still = []
        d5 = self.decay ** 5
        for due, sgn, w, em in self.pending:
            if step >= due:
                move = sgn * (mid - em) / tick
                if move <= 0:
                    # block was absorbed: flip the bet
                    self.impulse -= 2.0 * sgn * w * d5
                elif move >= 1:
                    self.impulse += 0.3 * sgn * w * d5
            else:
                still.append((due, sgn, w, em))
        self.pending = still[-200:]

        self.absimp_ema = 0.98 * self.absimp_ema + 0.02 * abs(self.impulse)
        scale = max(self.absimp_ema * 1.5, 0.5)
        target = int(round(self.max_pos * math.tanh(self.impulse / scale)))
        target = max(-self.max_pos, min(self.max_pos, target))

        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        orders = []
        diff = target - pos
        if abs(diff) >= 3 or (diff != 0 and self.idle >= 2):
            side = "buy" if diff > 0 else "sell"
            q = self._clip_qty(side, abs(diff), pos)
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": q})
        elif diff != 0:
            side = "buy" if diff > 0 else "sell"
            q = self._clip_qty(side, abs(diff), pos)
            spread = ba - bb
            if q > 0:
                if side == "buy":
                    px = bb + tick if spread > 1.5 * tick else bb
                else:
                    px = ba - tick if spread > 1.5 * tick else ba
                px = round(round(px / tick) * tick, 2)
                orders.append({"side": side, "type": "limit", "price": px, "qty": q})
        else:
            if self.idle >= 2:
                if pos != 0:
                    side = "sell" if pos > 0 else "buy"
                else:
                    side = "buy" if self.impulse >= 0 else "sell"
                q = self._clip_qty(side, 1, pos)
                if q > 0:
                    orders.append({"side": side, "type": "market", "qty": q})

        self.prev_trades = cur
        self.prev_mid = mid
        self.prev_bid = bb
        self.prev_ask = ba
        return orders[: self.max_orders]
