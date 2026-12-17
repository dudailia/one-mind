# Strategy: Absorption fader that measures, over a ~25-step window, how much signed trade flow was NOT reflected in the mid's movement (flow residual after a rolling regression on price change) and leans against that unexplained flow, stepping inventory toward a tanh target with small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.W = 25
        self.a_stat = 1.0 / 250.0
        self.fbuf = [0.0] * self.W
        self.mbuf = [0.0] * self.W
        self.bi = 0
        self.F = 0.0
        self.M = 0.0

        self.mF = 0.0
        self.mM = 0.0
        self.cFF = 1.0
        self.cMM = (self.tick ** 2)
        self.cFM = 0.0
        self.vR = 1.0
        self.stat_n = 0

        self.prev_trades = None
        self.last_mid = None
        self.n = 0
        self.target_cap = int(0.8 * self.max_pos)
        self.last_pos = None
        self.idle = 0

    def _clip_qty(self, side, qty, pos):
        room = (self.max_pos - pos) if side == "buy" else (self.max_pos + pos)
        return int(max(0, min(qty, self.max_qty, room)))

    def _new_trades(self, cur):
        prev = self.prev_trades
        if prev is None:
            return []
        lp = len(prev)
        for s in range(lp + 1):
            tail = prev[s:]
            lt = lp - s
            if cur[:lt] == tail:
                return cur[lt:]
        return cur

    def on_tick(self, obs: dict) -> list:
        try:
            mid = float(obs.get("mid", 0.0) or 0.0)
            pos = int(obs.get("position", 0))
            if not (mid > 0) or math.isnan(mid):
                bb = obs.get("best_bid")
                ba = obs.get("best_ask")
                if bb and ba and bb > 0 and ba > 0:
                    mid = 0.5 * (float(bb) + float(ba))
                else:
                    return []

            tp = obs.get("trade_prices") or []
            tv = obs.get("trade_volumes") or []
            k = min(len(tp), len(tv))
            cur = [(float(tp[i]), float(tv[i])) for i in range(k)]
            new = self._new_trades(cur)
            self.prev_trades = cur

            f = 0.0
            for _, v in new:
                f += v
            m = 0.0 if self.last_mid is None else (mid - self.last_mid)
            self.last_mid = mid
            self.n += 1

            # Rolling window sums of flow and price move
            old_f = self.fbuf[self.bi]
            old_m = self.mbuf[self.bi]
            self.fbuf[self.bi] = f
            self.mbuf[self.bi] = m
            self.bi = (self.bi + 1) % self.W
            self.F += f - old_f
            self.M += m - old_m

            signal = 0.0
            if self.n >= self.W:
                a = self.a_stat
                if self.stat_n == 0:
                    self.mF = self.F
                    self.mM = self.M
                dF = self.F - self.mF
                dM = self.M - self.mM
                self.mF += a * dF
                self.mM += a * dM
                self.cFF = (1 - a) * self.cFF + a * dF * dF
                self.cMM = (1 - a) * self.cMM + a * dM * dM
                self.cFM = (1 - a) * self.cFM + a * dF * dM
                self.stat_n += 1

                cmm = max(self.cMM, 1e-12)
                beta = self.cFM / cmm
                R = dF - beta * dM
                if self.stat_n == 1:
                    self.vR = max(R * R, 1.0)
                self.vR = (1 - a) * self.vR + a * R * R
                z = R / math.sqrt(max(self.vR, 1e-9))
                z = max(-4.0, min(4.0, z))
                warm = min(1.0, self.stat_n / 60.0)
                # Unexplained buying (absorbed by a hidden seller) -> lean short, and vice versa
                signal = -math.tanh(0.9 * z) * warm

            target = int(round(self.target_cap * signal))
            target = max(-self.max_pos, min(self.max_pos, target))

            if self.last_pos is not None and pos == self.last_pos:
                self.idle += 1
            else:
                self.idle = 0
            self.last_pos = pos

            orders = []
            diff = target - pos
            if abs(diff) >= 3:
                step = int(math.ceil(abs(diff) * 0.4))
                step = max(1, min(step, self.max_qty))
                side = "buy" if diff > 0 else "sell"
                q = self._clip_qty(side, step, pos)
                if q > 0:
                    orders.append({"side": side, "type": "market", "qty": q})
            elif self.idle >= 2:
                if diff > 0:
                    side = "buy"
                elif diff < 0:
                    side = "sell"
                else:
                    side = "buy" if (self.n // 3) % 2 == 0 else "sell"
                q = self._clip_qty(side, 1, pos)
                if q == 0:
                    side = "sell" if side == "buy" else "buy"
                    q = self._clip_qty(side, 1, pos)
                if q > 0:
                    orders.append({"side": side, "type": "market", "qty": q})

            return orders[: self.max_orders]
        except Exception:
            return []
