# Strategy: Own-fill toxicity learner that quotes passively at the touch, measures the 8-step markout of its own passive fills to learn whether its counterparties are informed (toxic) or noise (benign), then trades against recent fill flow when it is toxic (flips the inventory it was just handed) or holds and adds to it when benign (harvesting reversion), skewing quote sizes and using small market orders to reach that learned target.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.H = 8                      # markout horizon (steps)
        self.prev_pos = 0
        self.prev_mid = None
        self.var = (2 * self.tick) ** 2
        self.last_bid_q = None
        self.last_ask_q = None
        self.last_mkt = 0               # signed market qty sent last step
        self.last_bid_px = None
        self.last_ask_px = None
        self.pending = []               # (step, signed qty, price)
        self.tau = 0.0                  # signed toxicity: >0 benign, <0 toxic
        self.tau_n = 0.0
        self.flow = 0.0                 # decayed recent passive fill flow
        self.idle = 0

    def _vol(self):
        return max(math.sqrt(self.var), self.tick)

    def on_tick(self, obs: dict) -> list:
        step = int(obs.get("step", 0))
        mid = float(obs.get("mid", 0.0))
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        best_bid = float(obs.get("best_bid", mid - self.tick)) if bids else mid - self.tick
        best_ask = float(obs.get("best_ask", mid + self.tick)) if asks else mid + self.tick
        if not (mid > 0) or not math.isfinite(mid):
            return []
        if best_ask <= best_bid:
            best_bid = mid - self.tick
            best_ask = mid + self.tick

        # volatility update
        if self.prev_mid is not None:
            d = mid - self.prev_mid
            self.var = 0.97 * self.var + 0.03 * d * d
        self.prev_mid = mid
        vol = self._vol()

        # attribute position change: remove our market order part, rest = passive fills
        dpos = pos - self.prev_pos
        passive = dpos - self.last_mkt
        if dpos != 0:
            self.idle = 0
        else:
            self.idle += 1
        if passive > 0 and self.last_bid_px is not None:
            self.pending.append((step, passive, self.last_bid_px))
        elif passive < 0 and self.last_ask_px is not None:
            self.pending.append((step, passive, self.last_ask_px))

        # decayed flow of passive fills
        self.flow = 0.8 * self.flow + float(passive)

        # evaluate matured markouts
        keep = []
        denom = vol * math.sqrt(self.H)
        for (s, q, px) in self.pending:
            if step - s >= self.H:
                m = math.copysign(1.0, q) * (mid - px) / denom
                m = max(-3.0, min(3.0, m))
                w = min(abs(q) / 5.0, 1.0) * 0.06
                self.tau = (1 - w) * self.tau + w * m
                self.tau_n = min(self.tau_n + w, 1.0)
            else:
                keep.append((s, q, px))
        self.pending = keep[-200:]

        # learned target: benign -> keep/add to what we were handed; toxic -> flip it
        conf = self.tau_n
        tau = max(-1.0, min(1.0, self.tau)) * conf
        target = 6.0 * tau * self.flow
        # mild inventory decay so we don't drift when signal is weak
        target += -0.15 * pos * (1.0 - abs(tau))
        target = int(round(max(-60.0, min(60.0, target))))
        gap = target - pos

        orders = []
        mkt = 0

        # liquidity-taking toward target when gap is large
        if abs(gap) >= 12:
            q = min(self.max_qty, abs(gap) // 2)
            mkt = q if gap > 0 else -q
        elif self.idle >= 3:
            q = max(1, min(3, abs(gap)))
            if gap > 0:
                mkt = q
            elif gap < 0:
                mkt = -q
            else:
                mkt = -q if pos > 0 else q
        if mkt != 0:
            if mkt > 0 and pos + mkt > self.max_pos:
                mkt = max(0, self.max_pos - pos)
            if mkt < 0 and pos + mkt < -self.max_pos:
                mkt = min(0, -self.max_pos - pos)
        if mkt > 0:
            orders.append({"side": "buy", "type": "market", "qty": int(mkt)})
        elif mkt < 0:
            orders.append({"side": "sell", "type": "market", "qty": int(-mkt)})

        # passive quotes: back off a tick when fills are toxic
        off = 1 if tau < -0.25 else 0
        bid_px = round(best_bid - off * self.tick, 2)
        ask_px = round(best_ask + off * self.tick, 2)
        if ask_px <= bid_px:
            ask_px = round(bid_px + self.tick, 2)

        post = pos + mkt
        g2 = target - post
        bq = int(max(0, min(self.max_qty, round(4 + g2 / 4.0))))
        aq = int(max(0, min(self.max_qty, round(4 - g2 / 4.0))))
        bq = min(bq, max(0, self.max_pos - post))
        aq = min(aq, max(0, self.max_pos + post))

        self.last_bid_px = None
        self.last_ask_px = None
        if bq > 0 and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": bq})
            self.last_bid_px = bid_px
        if aq > 0 and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": aq})
            self.last_ask_px = ask_px

        self.last_mkt = mkt
        self.prev_pos = pos
        return orders
