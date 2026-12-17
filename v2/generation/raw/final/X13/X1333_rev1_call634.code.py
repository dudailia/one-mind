# Strategy: Medium-horizon variance-ratio regime trader that estimates the 10-step variance ratio of mid returns over a ~200-step window, converts it into a smoothed z-statistic of trending versus mean-reverting behaviour, and follows the last 10-step volatility-normalised move when the market is trending (fading it when reverting), steering inventory toward that target with small market orders plus a passive joining quote.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.ts = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.N = 200
        self.q = 10
        self.rets = []
        self.prev_mid = None
        self.zvr_s = 0.0
        self.target = 0.0
        self.last_pos = 0
        self.idle = 0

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
        pos = int(obs.get("position", 0))

        if self.prev_mid is not None and self.prev_mid > 0:
            self.rets.append(math.log(mid / self.prev_mid))
            if len(self.rets) > self.N + 20:
                self.rets = self.rets[-(self.N + 20):]
        self.prev_mid = mid

        q = self.q
        signal = 0.0
        n_avail = len(self.rets)
        if n_avail >= 40:
            N = min(n_avail, self.N)
            r = np.asarray(self.rets[-N:], dtype=float)
            mu = r.mean()
            dev = r - mu
            v1 = float(np.mean(dev * dev))
            if v1 > 1e-14:
                cs = np.concatenate(([0.0], np.cumsum(r)))
                sums = cs[q:] - cs[:-q]
                vq = float(np.mean((sums - q * mu) ** 2))
                vr = vq / (q * v1)
                se = math.sqrt(2.0 * (2 * q - 1) * (q - 1) / (3.0 * q * N))
                zvr = (vr - 1.0) / max(se, 1e-6)
                zvr = max(-6.0, min(6.0, zvr))
                self.zvr_s = 0.95 * self.zvr_s + 0.05 * zvr
                move = (float(np.sum(r[-q:])) - q * mu) / math.sqrt(q * v1)
                move = max(-4.0, min(4.0, move))
                regime = math.tanh(self.zvr_s / 1.5)
                signal = regime * math.tanh(move / 1.5)

        self.target = 0.85 * self.target + 0.15 * self.maxp * 1.3 * signal
        tgt = int(round(max(-self.maxp, min(self.maxp, self.target))))

        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        orders = []
        diff = tgt - pos
        mbuy = 0
        msell = 0
        if diff != 0 and (abs(diff) >= 2 or self.idle >= 1):
            qty = min(abs(diff), self.maxq)
            if diff > 0:
                qty = min(qty, self.maxp - pos)
                if qty > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(qty)})
                    mbuy = qty
            else:
                qty = min(qty, self.maxp + pos)
                if qty > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(qty)})
                    msell = qty
        elif self.idle >= 2:
            # keep active: one lot along the regime signal, or toward flat
            if signal > 0 or (signal == 0 and pos < 0):
                if self.maxp - pos > 0:
                    orders.append({"side": "buy", "type": "market", "qty": 1})
                    mbuy = 1
            else:
                if self.maxp + pos > 0:
                    orders.append({"side": "sell", "type": "market", "qty": 1})
                    msell = 1

        # passive joining quote on the side of the remaining target gap
        if best_bid and best_ask and best_ask > best_bid and len(orders) < self.maxo:
            rem = diff - mbuy + msell
            if rem > 0:
                bq = int(max(0, min(1 + rem // 2, self.maxq, self.maxp - pos - mbuy)))
                if bq > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._px(best_bid), "qty": bq})
            elif rem < 0:
                sq = int(max(0, min(1 + (-rem) // 2, self.maxq, self.maxp + pos - msell)))
                if sq > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._px(best_ask), "qty": sq})

        return orders
