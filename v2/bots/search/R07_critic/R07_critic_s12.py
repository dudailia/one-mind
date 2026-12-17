# Strategy: Quote-revision and tape-tick divergence trader that ignores price trends entirely and instead tracks two fast microstructure signals, one-sided best-quote revisions (passive repricing on one side of the book while the other side stays put) and the gap between tick-rule direction and reported aggressor sign on new prints (price moving against the aggressor, which exposes urgent passive liquidity), self-calibrates their sign and strength online against realized 4-step mid changes, and steers inventory toward the resulting short-horizon target.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_bb = None
        self.prev_ba = None
        self.prev_trades = []
        self.last_trade_p = None
        self.last_tick = 0
        self.A = 0.0            # decayed one-sided quote revision pressure (ticks)
        self.absA = 1.0
        self.D = 0.0            # decayed tick-rule vs aggressor divergence volume
        self.vabs = 1.0
        self.H = 4
        self.mids = []
        self.zbuf = []
        self.cxy = 0.0
        self.cxx = 1e-6
        self.cyy = 1e-6
        self.ncal = 0
        self.s2 = (2.0 * self.tick) ** 2
        self.prev_mid = None
        self.last_pos = None
        self.idle = 0

    def _clip_qty(self, side, qty, pos):
        if side == "buy":
            qty = min(qty, self.max_pos - pos)
        else:
            qty = min(qty, self.max_pos + pos)
        return int(max(0, min(qty, self.max_q)))

    def _new_trade_count(self, cur):
        prev = self.prev_trades
        L = len(prev)
        n = len(cur)
        for s in range(L + 1):
            m = L - s
            if m <= n and cur[:m] == prev[s:]:
                return n - m
        return n

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        if not (mid > 0) or math.isnan(mid):
            return []
        bb = float(obs.get("best_bid", 0.0) or 0.0)
        ba = float(obs.get("best_ask", 0.0) or 0.0)
        if not (bb > 0):
            bb = mid - self.tick
        if not (ba > 0) or ba <= bb:
            ba = bb + self.tick

        # activity bookkeeping
        if self.last_pos is not None and pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        # volatility of mid changes
        if self.prev_mid is not None:
            dm = mid - self.prev_mid
            self.s2 = 0.95 * self.s2 + 0.05 * dm * dm
        self.prev_mid = mid
        sig = math.sqrt(max(self.s2, (0.5 * self.tick) ** 2))

        # --- Signal A: one-sided quote revisions ---
        one = 0.0
        if self.prev_bb is not None:
            db = int(round((bb - self.prev_bb) / self.tick))
            da = int(round((ba - self.prev_ba) / self.tick))
            if db != 0 and da == 0:
                one = float(db)
            elif da != 0 and db == 0:
                one = float(da)
            elif db != 0 and da != 0 and (db > 0) != (da > 0):
                one = float(db + da)
            else:
                one = 0.0  # common shift of both quotes: ignored (no trend-following)
            one = max(-3.0, min(3.0, one))
        self.prev_bb, self.prev_ba = bb, ba
        self.A = 0.75 * self.A + one
        self.absA = 0.97 * self.absA + 0.03 * abs(self.A)
        A_n = self.A / (self.absA + 1e-6)
        A_n = max(-3.0, min(3.0, A_n))

        # --- Signal D: tick-rule vs aggressor divergence on new prints ---
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        n = min(len(tp), len(tv))
        cur = [(float(tp[i]), float(tv[i])) for i in range(n)]
        n_new = self._new_trade_count(cur) if n > 0 else 0
        dsum = 0.0
        vsum = 0.0
        for i in range(n - n_new, n):
            p, v = cur[i]
            if i > 0:
                pp = cur[i - 1][0]
            else:
                pp = self.last_trade_p
            tk = 0
            if pp is not None:
                if p > pp + 1e-9:
                    tk = 1
                elif p < pp - 1e-9:
                    tk = -1
            if tk == 0:
                tk = self.last_tick
            self.last_tick = tk
            ag = 1 if v > 0 else (-1 if v < 0 else 0)
            av = abs(v)
            dsum += 0.5 * (tk - ag) * av
            vsum += av
        if n > 0:
            self.last_trade_p = cur[-1][0]
        self.prev_trades = cur
        self.D = 0.8 * self.D + dsum
        self.vabs = 0.8 * self.vabs + vsum
        D_n = self.D / (self.vabs + 1e-6)
        D_n = max(-1.0, min(1.0, D_n))

        z = 0.5 * A_n + 1.5 * D_n

        # --- online calibration against realized H-step mid change ---
        self.mids.append(mid)
        self.zbuf.append(z)
        H = self.H
        if len(self.mids) > H + 1:
            self.mids.pop(0)
            self.zbuf.pop(0)
        if len(self.mids) == H + 1:
            zp = self.zbuf[0]
            ret = (mid - self.mids[0]) / sig
            ret = max(-6.0, min(6.0, ret))
            self.cxy = 0.99 * self.cxy + 0.01 * zp * ret
            self.cxx = 0.99 * self.cxx + 0.01 * zp * zp
            self.cyy = 0.99 * self.cyy + 0.01 * ret * ret
            self.ncal += 1
        corr = self.cxy / math.sqrt(max(self.cxx * self.cyy, 1e-12))
        w = min(1.0, self.ncal / 300.0)
        calib = (1.0 - w) * 0.6 + w * max(-1.0, min(1.0, 5.0 * corr))
        if abs(calib) < 0.25:
            calib = 0.25 if calib >= 0 else -0.25

        score = 0.9 * calib * z
        target = int(round(self.max_pos * math.tanh(score)))
        target = max(-self.max_pos, min(self.max_pos, target))

        orders = []
        diff = target - pos
        if abs(diff) >= 6:
            side = "buy" if diff > 0 else "sell"
            q = self._clip_qty(side, abs(diff), pos)
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": q})
            rem = abs(diff) - q
            if rem > 0:
                npos = pos + (q if side == "buy" else -q)
                q2 = self._clip_qty(side, rem, npos)
                if q2 > 0:
                    px = bb if side == "buy" else ba
                    orders.append({"side": side, "type": "limit",
                                   "price": round(px, 2), "qty": q2})
        elif diff != 0:
            side = "buy" if diff > 0 else "sell"
            q = self._clip_qty(side, abs(diff), pos)
            if q > 0:
                if self.idle >= 2:
                    orders.append({"side": side, "type": "market", "qty": q})
                else:
                    px = bb if side == "buy" else ba
                    orders.append({"side": side, "type": "limit",
                                   "price": round(px, 2), "qty": q})
        elif self.idle >= 3:
            d = calib * z
            side = "buy" if d > 0 else "sell"
            if pos >= self.max_pos - 1:
                side = "sell"
            elif pos <= -self.max_pos + 1:
                side = "buy"
            q = self._clip_qty(side, 1, pos)
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": q})

        # passive improvement inside a wide spread on the signal side
        spread_ticks = int(round((ba - bb) / self.tick))
        if spread_ticks >= 2 and len(orders) < self.max_orders and abs(score) > 0.2:
            if score > 0:
                q = self._clip_qty("buy", 2, pos)
                if q > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(bb + self.tick, 2), "qty": q})
            else:
                q = self._clip_qty("sell", 2, pos)
                if q > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(ba - self.tick, 2), "qty": q})

        return orders[: self.max_orders]
