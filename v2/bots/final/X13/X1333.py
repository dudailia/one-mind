# Strategy: Online ternary state-transition learner that classifies each step by the joint pattern of the last two tick-signs of the mid and the direction of the latest spread change, learns with decayed, mirrored, drift-neutral statistics which of the 27 micro-states precede positive or negative 3-step mid moves, and steers inventory toward the learned t-statistic using market orders for large gaps plus passive touch quotes.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.ts = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.H = 3
        self.decay = 0.995
        self.k0 = 6.0
        self.w = np.zeros(27)
        self.s1 = np.zeros(27)
        self.s2 = np.zeros(27)
        self.mids = []
        self.states = []
        self.prev_spread = None
        self.prev_sm = 0
        self.vol = None
        self.drift = 0.0
        self.target = 0.0
        self.last_pos = 0
        self.idle = 0

    def _sgn(self, x, thr):
        if x > thr:
            return 1
        if x < -thr:
            return -1
        return 0

    def _idx(self, a, b, c):
        return (a + 1) * 9 + (b + 1) * 3 + (c + 1)

    def _px(self, p):
        return round(round(p / self.ts) * self.ts, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        ts = self.ts
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        if (best_bid is None or best_bid != best_bid) and bids:
            best_bid = bids[0][0]
        if (best_ask is None or best_ask != best_ask) and asks:
            best_ask = asks[0][0]
        mid = obs.get("mid")
        if mid is None or mid != mid or mid <= 0:
            if best_bid and best_ask:
                mid = 0.5 * (best_bid + best_ask)
            else:
                return []
        spread = obs.get("spread")
        if spread is None or spread != spread:
            spread = (best_ask - best_bid) if (best_bid and best_ask) else ts
        pos = int(obs.get("position", 0))

        # --- features ---
        if self.mids:
            dmid = mid - self.mids[-1]
        else:
            dmid = 0.0
        if self.vol is None:
            self.vol = max(abs(dmid), ts)
        else:
            self.vol = 0.97 * self.vol + 0.03 * abs(dmid)
        vol = max(self.vol, 0.5 * ts)

        sm = self._sgn(dmid, 0.25 * ts)
        ds = 0 if self.prev_spread is None else self._sgn(spread - self.prev_spread, 0.5 * ts)
        state = self._idx(sm, self.prev_sm, ds)
        self.prev_sm = sm
        self.prev_spread = spread

        self.mids.append(mid)
        self.states.append(state)
        H = self.H
        if len(self.mids) > H + 5:
            self.mids = self.mids[-(H + 5):]
            self.states = self.states[-(H + 5):]

        # --- learning: state at t-H -> return over H steps ---
        if len(self.mids) > H:
            old = self.states[-1 - H]
            r = (mid - self.mids[-1 - H]) / (vol * math.sqrt(H))
            r = max(-4.0, min(4.0, r))
            self.drift = 0.99 * self.drift + 0.01 * r
            rr = r - self.drift
            a = old // 9 - 1
            b = (old // 3) % 3 - 1
            c = old % 3 - 1
            mir = self._idx(-a, -b, c)
            self.w *= self.decay
            self.s1 *= self.decay
            self.s2 *= self.decay
            self.w[old] += 1.0
            self.s1[old] += rr
            self.s2[old] += rr * rr
            self.w[mir] += 1.0
            self.s1[mir] -= rr
            self.s2[mir] += rr * rr

        # --- prediction for current state ---
        n = self.w[state]
        if n > 1.0:
            m = self.s1[state] / n
            var = max(self.s2[state] / n - m * m, 0.25)
            z = self.s1[state] / math.sqrt((n + self.k0) * var)
        else:
            z = 0.0
        signal = math.tanh(z / 1.5)
        self.target = 0.6 * self.target + 0.4 * self.maxp * signal
        tgt = int(round(max(-self.maxp, min(self.maxp, self.target))))

        # --- activity tracking ---
        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        orders = []
        diff = tgt - pos
        mbuy = 0
        msell = 0
        if abs(diff) >= 4 or (self.idle >= 2 and diff != 0):
            q = min(abs(diff), self.maxq)
            if diff > 0:
                q = min(q, self.maxp - pos)
                if q > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
                    mbuy = q
            else:
                q = min(q, self.maxp + pos)
                if q > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                    msell = q
        elif self.idle >= 2:
            # keep active: nudge one lot toward flat, or along the signal
            if pos > 0 or (pos == 0 and signal < 0):
                if self.maxp + pos > 0:
                    orders.append({"side": "sell", "type": "market", "qty": 1})
                    msell = 1
            else:
                if self.maxp - pos > 0:
                    orders.append({"side": "buy", "type": "market", "qty": 1})
                    mbuy = 1

        # --- passive quotes at / inside the touch, skewed by remaining gap ---
        if best_bid and best_ask and best_ask > best_bid:
            rem = diff - mbuy + msell
            bq = 2 + max(rem, 0) // 2
            sq = 2 + max(-rem, 0) // 2
            bq = int(max(0, min(bq, self.maxq, self.maxp - pos - mbuy)))
            sq = int(max(0, min(sq, self.maxq, self.maxp + pos - msell)))
            bpx = best_bid
            apx = best_ask
            if spread >= 2.5 * ts:
                if rem > 0:
                    bpx = best_bid + ts
                elif rem < 0:
                    apx = best_ask - ts
            bpx = self._px(bpx)
            apx = self._px(apx)
            if bpx >= apx:
                bpx = self._px(best_bid)
                apx = self._px(best_ask)
            if bq > 0 and len(orders) < self.maxo:
                orders.append({"side": "buy", "type": "limit", "price": bpx, "qty": bq})
            if sq > 0 and len(orders) < self.maxo:
                orders.append({"side": "sell", "type": "limit", "price": apx, "qty": sq})

        return orders
