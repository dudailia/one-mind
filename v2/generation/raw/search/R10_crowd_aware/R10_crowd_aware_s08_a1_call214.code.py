# Strategy: Trades the divergence between large-trade and small-trade order flow, plus flow absorption (heavy signed volume that fails to move price) and deep-book walls, executing toward a quantized target position with a guaranteed minimum trading cadence.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.score_ema = 0.0
        self.alpha = 0.25
        self.last_pos = 0
        self.idle = 0
        self.target = 0

    def _round(self, px):
        return round(round(px / self.tick) * self.tick, 2)

    def _signals(self, obs):
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        n = min(len(tp), len(tv))
        s_div = 0.0
        s_abs = 0.0
        if n >= 10:
            p = np.asarray(tp[-n:], dtype=float)
            v = np.asarray(tv[-n:], dtype=float)
            av = np.abs(v)
            tot = float(av.sum())
            if tot > 0:
                thr = float(np.median(av))
                large = av > thr
                L = float(v[large].sum())
                S = float(v[~large].sum())
                # Follow large ("informed") flow, fade small flow when they diverge.
                s_div = (L - S) / tot
                net = float(v.sum()) / tot
                d = np.diff(p)
                sd = float(np.std(d)) if d.size > 1 else 0.0
                if sd <= 0:
                    sd = self.tick
                dp = (p[-1] - p[0]) / (sd * math.sqrt(max(n - 1, 1)))
                # Flow that fails to move price -> the passive side is absorbing it.
                s_abs = -(net - math.tanh(dp))
                s_abs = max(-1.5, min(1.5, s_abs))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        B = sum(float(q) for _, q in bids[2:5])
        A = sum(float(q) for _, q in asks[2:5])
        s_wall = (B - A) / (B + A) if (B + A) > 0 else 0.0
        return 0.5 * s_div + 0.35 * s_abs + 0.15 * s_wall

    def on_tick(self, obs: dict) -> list:
        try:
            pos = int(obs.get("position", 0))
            if pos != self.last_pos:
                self.idle = 0
            else:
                self.idle += 1
            self.last_pos = pos

            raw = self._signals(obs)
            self.score_ema = (1 - self.alpha) * self.score_ema + self.alpha * raw
            tgt = self.max_pos * math.tanh(2.0 * self.score_ema)
            tgt = int(round(tgt / 10.0)) * 10
            tgt = max(-self.max_pos, min(self.max_pos, tgt))
            self.target = tgt

            bb = obs.get("best_bid")
            ba = obs.get("best_ask")
            mid = obs.get("mid")
            if bb is None or ba is None or not (bb > 0 and ba > 0) or ba < bb:
                if mid is None or not mid > 0:
                    return []
                bb = mid - self.tick
                ba = mid + self.tick

            diff = tgt - pos
            orders = []

            if diff == 0:
                if self.idle >= 2:
                    # Keep cadence: small probe in the direction of the deep-book lean / raw signal.
                    side = "buy" if raw >= 0 else "sell"
                    if pos >= self.max_pos:
                        side = "sell"
                    elif pos <= -self.max_pos:
                        side = "buy"
                    px = self._round(ba if side == "buy" else bb)
                    orders.append({"side": side, "type": "limit", "price": px, "qty": 2})
                else:
                    # Passive two-tick-deep quotes asymmetric around target to catch flow.
                    q = 3
                    if pos > -self.max_pos:
                        orders.append({"side": "sell", "type": "limit",
                                       "price": self._round(ba), "qty": q})
                    if pos < self.max_pos:
                        orders.append({"side": "buy", "type": "limit",
                                       "price": self._round(bb), "qty": q})
                return orders[: self.max_orders]

            side = "buy" if diff > 0 else "sell"
            qty = min(abs(diff), self.max_qty)
            aggressive = abs(diff) >= 30 or self.idle >= 2
            if aggressive:
                px = ba if side == "buy" else bb
                orders.append({"side": side, "type": "limit",
                               "price": self._round(px), "qty": qty})
            else:
                # Split: part crosses, part joins the passive side.
                cross_q = max(1, qty // 2)
                pass_q = qty - cross_q
                px_c = ba if side == "buy" else bb
                orders.append({"side": side, "type": "limit",
                               "price": self._round(px_c), "qty": cross_q})
                if pass_q > 0:
                    px_p = bb if side == "buy" else ba
                    orders.append({"side": side, "type": "limit",
                                   "price": self._round(px_p), "qty": pass_q})
            return orders[: self.max_orders]
        except Exception:
            return []
