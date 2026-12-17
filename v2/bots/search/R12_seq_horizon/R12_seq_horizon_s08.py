# Strategy: Liquidity-absorption follower that detects stretches where heavy one-sided aggressive trade flow fails to move the mid (passive liquidity absorbing it), leans with the absorbing side via a slowly decaying conviction score, and holds that position for roughly 50-300 steps with vol-scaled stops and a time stop.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.flows = []
        self.prev_trades = None
        self.S = 0.0
        self.decay = 0.993          # half-life ~100 steps
        self.W = 40                 # absorption window
        self.hold = 0
        self.entry = None
        self.last_sign = 0
        self.last_pos = 0
        self.idle = 0
        self.cooldown = 0
        self.jit = 1

    # ---------- helpers ----------
    def _new_flow(self, cur):
        prev = self.prev_trades
        if prev is None:
            return 0.0
        n = len(prev)
        for s in range(n + 1):
            m = n - s
            if m <= len(cur) and cur[:m] == prev[s:]:
                return float(sum(v for _, v in cur[m:]))
        return float(sum(v for _, v in cur))

    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    @staticmethod
    def _sgn(x):
        return 1 if x > 0 else (-1 if x < 0 else 0)

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        mid = float(obs["mid"])
        pos = int(obs["position"])
        tp = obs.get("trade_prices", []) or []
        tv = obs.get("trade_volumes", []) or []
        cur = list(zip(tp, tv))
        nf = self._new_flow(cur)
        self.prev_trades = cur

        self.mids.append(mid)
        self.flows.append(nf)
        if len(self.mids) > 500:
            self.mids = self.mids[-500:]
            self.flows = self.flows[-500:]

        # ----- position bookkeeping -----
        psign = self._sgn(pos)
        if psign != self.last_sign:
            self.hold = 0
            self.entry = mid if psign != 0 else None
        else:
            if psign != 0:
                self.hold += 1
                if abs(pos) > abs(self.last_pos) and self.entry is not None:
                    add = abs(pos) - abs(self.last_pos)
                    self.entry = (self.entry * abs(self.last_pos) + mid * add) / abs(pos)
        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0

        # ----- signal -----
        self.S *= self.decay
        sig = None
        n = len(self.mids)
        if n >= 101:
            d = np.diff(np.array(self.mids[-101:]))
            sig = max(float(np.std(d)), 0.5 * self.tick)
            fl = np.array(self.flows[-100:])
            fsd = float(np.std(fl))
            if fsd > 1e-9 and self.cooldown <= 0:
                W = self.W
                F = float(np.sum(self.flows[-W:])) - float(np.mean(fl)) * W
                R = self.mids[-1] - self.mids[-W - 1]
                zF = F / (fsd * math.sqrt(W))
                zR = R / (sig * math.sqrt(W))
                sF = self._sgn(zF)
                follow = zR * sF
                if abs(zF) > 1.5 and follow < 0.5:
                    # flow absorbed: lean with passive (absorbing) side
                    imp = -sF * (abs(zF) - 1.5) * min(1.5, 0.5 - follow) * 0.15
                    self.S += imp
                elif abs(zF) > 1.5 and follow > 1.5 and self._sgn(self.S) == -sF:
                    # absorber overwhelmed: conviction erodes
                    self.S *= 0.9
                self.S = max(-6.0, min(6.0, self.S))

        if self.cooldown > 0:
            self.cooldown -= 1
            self.S = 0.0

        target = int(round(self.max_pos * math.tanh(self.S / 1.5)))

        # ----- risk exits -----
        forced = False
        if pos != 0 and self.entry is not None and sig is not None:
            adverse = (mid - self.entry) * psign
            if adverse < -2.5 * sig * math.sqrt(self.hold + 25):
                self.S = 0.0
                target = 0
                self.cooldown = 40
                forced = True
        if pos != 0 and self.hold > 300:
            self.S = 0.0
            target = 0
            self.cooldown = 20
            forced = True

        # minimum holding: don't flip/exit early on signal noise
        if (not forced) and pos != 0 and self.hold < 50 and self._sgn(target) != psign:
            target = psign * max(abs(pos) // 2, 5)

        target = max(-self.max_pos, min(self.max_pos, target))

        # ----- execution -----
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        spread = float(obs.get("spread", 2 * self.tick) or 2 * self.tick)
        bb = float(bids[0][0]) if bids else float(obs.get("best_bid", mid - spread / 2))
        ba = float(asks[0][0]) if asks else float(obs.get("best_ask", mid + spread / 2))
        if not (ba > bb):
            bb, ba = mid - self.tick, mid + self.tick

        orders = []
        diff = target - pos
        ad = abs(diff)
        if ad >= 3:
            side = "buy" if diff > 0 else "sell"
            take = min(self.max_q, int(math.ceil(ad / 4.0)))
            if forced:
                take = min(self.max_q, ad)
            take = max(1, take)
            px = ba if side == "buy" else bb
            orders.append({"side": side, "type": "limit", "price": self._rt(px), "qty": take})
            rest = min(self.max_q, ad - take)
            if rest > 0 and not forced:
                ppx = bb if side == "buy" else ba
                orders.append({"side": side, "type": "limit", "price": self._rt(ppx), "qty": min(rest, 3)})
        else:
            # near target: light passive quoting skewed toward target
            if diff > 0:
                orders.append({"side": "buy", "type": "limit", "price": self._rt(bb), "qty": 2})
            elif diff < 0:
                orders.append({"side": "sell", "type": "limit", "price": self._rt(ba), "qty": 2})
            else:
                if pos < self.max_pos:
                    orders.append({"side": "buy", "type": "limit", "price": self._rt(bb), "qty": 1})
                if pos > -self.max_pos:
                    orders.append({"side": "sell", "type": "limit", "price": self._rt(ba), "qty": 1})
            # keep active: small marketable nudge if idle
            if self.idle >= 2:
                if diff != 0:
                    d1 = self._sgn(diff)
                else:
                    d1 = self.jit
                    self.jit = -self.jit
                if d1 > 0 and pos < self.max_pos:
                    orders.append({"side": "buy", "type": "limit", "price": self._rt(ba), "qty": 1})
                elif d1 < 0 and pos > -self.max_pos:
                    orders.append({"side": "sell", "type": "limit", "price": self._rt(bb), "qty": 1})

        self.last_pos = pos
        self.last_sign = psign
        return orders[: self.max_orders]
