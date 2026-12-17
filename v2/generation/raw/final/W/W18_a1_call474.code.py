# Strategy: Trade-sign run-length hazard trader that learns, with decaying counts, how likely a run of same-signed prints of each length is to continue, rides runs whose current length historically tends to persist and fades runs whose length historically tends to exhaust, weighting by the run's volume intensity and decaying the bet when the tape goes quiet.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.maxL = 16
        self.cont = np.ones(self.maxL + 1) * 0.5
        self.tot = np.ones(self.maxL + 1) * 1.0
        self.decay = 0.997

        self.prev_tape = None
        self.run_sign = 0
        self.run_len = 0
        self.run_vol = 0.0
        self.avg_vol = None
        self.age = 0

        self.last_pos = 0
        self.idle = 0
        self.score_ema = 0.0

    def _new_prints(self, cur):
        prev = self.prev_tape
        if prev is None:
            return []
        n = len(cur)
        lp = len(prev)
        for s in range(0, lp + 1):
            overlap = lp - s
            if overlap > n:
                continue
            if prev[s:] == cur[:overlap]:
                return cur[overlap:]
        return cur

    def _update_runs(self, prints):
        for _, v in prints:
            if v == 0:
                continue
            sg = 1 if v > 0 else -1
            av = abs(float(v))
            if self.avg_vol is None:
                self.avg_vol = av
            else:
                self.avg_vol = 0.98 * self.avg_vol + 0.02 * av
            if sg == self.run_sign:
                L = min(self.run_len, self.maxL)
                self.cont[L] += 1.0
                self.tot[L] += 1.0
                self.run_len += 1
                self.run_vol += av
            else:
                if self.run_sign != 0:
                    L = min(self.run_len, self.maxL)
                    self.tot[L] += 1.0
                self.run_sign = sg
                self.run_len = 1
                self.run_vol = av

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        pos = int(obs.get("position", 0))
        prices = obs.get("trade_prices", []) or []
        vols = obs.get("trade_volumes", []) or []
        tape = list(zip([float(p) for p in prices], [float(v) for v in vols]))

        new = self._new_prints(tape)
        self.prev_tape = tape

        self.cont *= self.decay
        self.tot *= self.decay
        self.cont = np.maximum(self.cont, 0.05)
        self.tot = np.maximum(self.tot, 0.1)

        if new:
            self._update_runs(new)
            self.age = 0
        else:
            self.age += 1

        # Position-change bookkeeping
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # Hazard-based signal
        score = 0.0
        if self.run_sign != 0 and self.run_len > 0:
            L = min(self.run_len, self.maxL)
            p_L = (self.cont[L] + 1.0) / (self.tot[L] + 2.0)
            pbar = float(self.cont.sum() / max(self.tot.sum(), 1e-9))
            pbar = min(max(pbar, 0.05), 0.95)
            sd = max(math.sqrt(pbar * (1.0 - pbar)), 0.15)
            edge = (p_L - pbar) / sd
            av = self.avg_vol if self.avg_vol else 1.0
            intensity = self.run_vol / (self.run_len * max(av, 1e-9))
            intensity = min(max(intensity, 0.5), 2.0)
            # longer runs carry more conviction either way (ride or fade)
            lenw = min(1.0, 0.4 + 0.15 * L)
            score = self.run_sign * edge * intensity * lenw
            score *= 0.85 ** self.age

        self.score_ema = 0.6 * self.score_ema + 0.4 * score
        target = int(round(max(-1.0, min(1.0, 2.5 * self.score_ema)) * self.max_pos))
        target = max(-self.max_pos, min(self.max_pos, target))

        orders = []
        gap = target - pos
        bb = float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(obs.get("best_ask", 0.0) or 0.0)

        if abs(gap) >= 2:
            q = min(self.max_qty, abs(gap))
            orders.append({"side": "buy" if gap > 0 else "sell", "type": "market", "qty": int(q)})
        elif abs(gap) == 1:
            if gap > 0 and bb > 0:
                orders.append({"side": "buy", "type": "limit", "price": self._round(bb), "qty": 1})
            elif gap < 0 and ba > 0:
                orders.append({"side": "sell", "type": "limit", "price": self._round(ba), "qty": 1})

        # Keep active: if idle too long, nudge with a small marketable trade
        if not any(o["type"] == "market" for o in orders) and self.idle >= 2:
            if target != 0:
                side = "buy" if target > pos or (target == pos and target > 0 and pos < self.max_pos) else "sell"
            elif pos != 0:
                side = "sell" if pos > 0 else "buy"
            else:
                side = "buy" if self.run_sign >= 0 else "sell"
            if side == "buy" and pos >= self.max_pos:
                side = "sell"
            if side == "sell" and pos <= -self.max_pos:
                side = "buy"
            orders = [{"side": side, "type": "market", "qty": 1}]

        # Passive quotes around the touch on the side favored by the signal
        if len(orders) < self.max_orders and bb > 0 and ba > 0 and ba > bb:
            if target > pos + 1 and pos < self.max_pos:
                orders.append({"side": "buy", "type": "limit", "price": self._round(bb), "qty": int(min(self.max_qty, max(1, (target - pos) // 3)))})
            elif target < pos - 1 and pos > -self.max_pos:
                orders.append({"side": "sell", "type": "limit", "price": self._round(ba), "qty": int(min(self.max_qty, max(1, (pos - target) // 3)))})

        return orders[: self.max_orders]
