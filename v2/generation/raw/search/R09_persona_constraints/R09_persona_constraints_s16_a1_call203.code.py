# Strategy: Reads the five-level book as a "liquidity candle" — heavy deep bids after a fall (a long lower shadow) signal buyers returning and are bought, three successive strengthening bid-heavy bodies with rising price signal exhaustion and are faded (mirrored for the sell side), with a mild fear/greed depth-imbalance lean otherwise, each position held about 2–10 steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.imbs = []
        self.target = 0
        self.direction = 0
        self.strength = 0
        self.hold_left = 0
        self.cooldown = 0
        self.weights = [1.0, 0.8, 0.6, 0.45, 0.3]

    def _levels(self, book):
        q = [0.0] * 5
        for i, lvl in enumerate(book[:5]):
            try:
                q[i] = max(0.0, float(lvl[1]))
            except Exception:
                q[i] = 0.0
        return q

    def on_tick(self, obs: dict) -> list:
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        if not bids or not asks:
            return []
        best_bid = float(obs.get("best_bid", bids[0][0]))
        best_ask = float(obs.get("best_ask", asks[0][0]))
        mid = float(obs.get("mid", 0.5 * (best_bid + best_ask)))
        pos = int(obs.get("position", 0))
        eps = 1e-9

        bq = self._levels(bids)
        aq = self._levels(asks)

        # Candle anatomy from the book: near levels = body, deep levels = shadows
        bn, bf = bq[0] + bq[1], bq[2] + bq[3] + bq[4]
        an, af = aq[0] + aq[1], aq[2] + aq[3] + aq[4]
        imb_far = (bf - af) / (bf + af + eps)
        far_bid_share = bf / (bn + bf + eps)
        far_ask_share = af / (an + af + eps)
        wb = sum(w * q for w, q in zip(self.weights, bq))
        wa = sum(w * q for w, q in zip(self.weights, aq))
        imb_w = (wb - wa) / (wb + wa + eps)

        self.mids.append(mid)
        self.imbs.append(imb_w)
        if len(self.mids) > 60:
            self.mids = self.mids[-60:]
        if len(self.imbs) > 20:
            self.imbs = self.imbs[-20:]

        signal, strength = 0, 0
        if len(self.mids) >= 6:
            move = (mid - self.mids[-6]) / self.tick
            spread_ticks = max(1.0, (best_ask - best_bid) / self.tick)
            thr = max(2.0, 1.5 * spread_ticks)

            # Long lower shadow: price fell, but deep bids stack up below -> buyers return
            if move <= -thr and imb_far > 0.15 and far_bid_share > 0.5:
                signal, strength = 1, 2
            # Long upper shadow: price rose, deep offers pile above -> sellers return
            elif move >= thr and imb_far < -0.15 and far_ask_share > 0.5:
                signal, strength = -1, 2
            else:
                i3 = self.imbs[-3:]
                m3 = self.mids[-3:]
                # Three rising bodies: the move is exhausted -> fade
                if (all(x > 0.05 for x in i3) and i3[2] > i3[1] > i3[0]
                        and m3[2] > m3[1] > m3[0]):
                    signal, strength = -1, 2
                elif (all(x < -0.05 for x in i3) and i3[2] < i3[1] < i3[0]
                        and m3[2] < m3[1] < m3[0]):
                    signal, strength = 1, 2
                # No clear pattern: lean with the balance of fear and greed
                elif imb_w > 0.12:
                    signal, strength = 1, 1
                elif imb_w < -0.12:
                    signal, strength = -1, 1

        # Position management: patient entries, fixed short holds
        if self.hold_left > 0:
            self.hold_left -= 1
            if strength == 2 and signal == -self.direction:
                self.direction = signal
                self.strength = 2
                self.target = signal * 40
                self.hold_left = int(np.random.randint(3, 10))
            elif strength == 2 and signal == self.direction and self.strength < 2:
                self.strength = 2
                self.target = signal * 40
        else:
            if self.direction != 0:
                self.direction = 0
                self.strength = 0
                self.target = 0
                self.cooldown = 1
            elif self.cooldown > 0:
                self.cooldown -= 1
            elif signal != 0:
                self.direction = signal
                self.strength = strength
                if strength == 2:
                    self.target = signal * 40
                    self.hold_left = int(np.random.randint(3, 10))
                else:
                    self.target = signal * 20
                    self.hold_left = int(np.random.randint(2, 7))

        tgt = max(-self.max_pos, min(self.max_pos, self.target))
        diff = tgt - pos
        orders = []
        if diff != 0:
            side = "buy" if diff > 0 else "sell"
            price = best_ask if diff > 0 else best_bid
            price = round(round(price / self.tick) * self.tick, 2)
            remaining = abs(diff)
            n = 0
            while remaining > 0 and n < min(3, self.max_orders):
                q = min(self.max_qty, remaining)
                orders.append({"side": side, "type": "limit", "price": price, "qty": int(q)})
                remaining -= q
                n += 1
        return orders
