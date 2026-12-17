# Strategy: Own-fill adverse-selection learner that quotes passively at or inside the touch, infers its own passive fills from position changes, scores each side's fills by drift-neutral 6-step markouts, and then holds or adds to fills on the side whose counterparties prove uninformed while flipping against fills on the side whose counterparties prove informed (toxic).
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.H = 6
        self.mids = []
        self.var = None
        self.drift = 0.0
        self.prev_pos = 0
        self.last_bid = None
        self.last_bq = 0
        self.last_ask = None
        self.last_aq = 0
        self.last_mkt = 0
        self.pending = []
        self.T = {1: 0.0, -1: 0.0}
        self.N = {1: 0.0, -1: 0.0}
        self.target = 0.0
        self.idle = 0
        self.quote_q = 3
        self.pos_cap = int(0.8 * self.max_pos)

    def _eff(self, s):
        n = self.N[s]
        return self.T[s] * n / (n + 6.0)

    def _rp(self, x):
        return round(round(x / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            self.last_bid = None
            self.last_bq = 0
            self.last_ask = None
            self.last_aq = 0
            self.last_mkt = 0
            try:
                self.prev_pos = int(obs.get("position", self.prev_pos))
            except Exception:
                pass
            return []

    def _run(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        mid = obs.get("mid")
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if bb is None and bids:
            bb = bids[0][0]
        if ba is None and asks:
            ba = asks[0][0]
        if mid is None or not np.isfinite(mid):
            if bb is not None and ba is not None:
                mid = 0.5 * (bb + ba)
            else:
                self.prev_pos = pos
                self.last_mkt = 0
                self.last_bid = None
                self.last_ask = None
                self.last_bq = 0
                self.last_aq = 0
                return []
        mid = float(mid)
        H = self.H

        # volatility and drift
        if self.mids:
            r = mid - self.mids[-1]
            self.var = r * r if self.var is None else 0.97 * self.var + 0.03 * r * r
        sigma = math.sqrt(self.var) if self.var is not None else self.tick
        sigma = max(sigma, 0.5 * self.tick)
        self.mids.append(mid)
        if len(self.mids) > H + 2:
            self.mids = self.mids[-(H + 2):]
        if len(self.mids) > H:
            dH = mid - self.mids[-1 - H]
            self.drift = 0.98 * self.drift + 0.02 * dH

        # infer own passive fill
        dpos = pos - self.prev_pos
        passive = dpos - self.last_mkt
        new_fill = None
        if passive > 0 and self.last_bid is not None and self.last_bq > 0:
            q = min(passive, self.last_bq)
            new_fill = (1, self.last_bid, q)
        elif passive < 0 and self.last_ask is not None and self.last_aq > 0:
            q = min(-passive, self.last_aq)
            new_fill = (-1, self.last_ask, q)
        if new_fill is not None:
            self.pending.append((step + H, new_fill[0], new_fill[1], new_fill[2], sigma))
            if len(self.pending) > 200:
                self.pending = self.pending[-200:]

        # resolve markouts
        if self.pending:
            keep = []
            for item in self.pending:
                due, s, p, q, sg = item
                if due <= step:
                    mk = s * (mid - p - self.drift) / (sg * math.sqrt(H))
                    mk = max(-4.0, min(4.0, mk))
                    self.N[s] = 0.98 * self.N[s] + 1.0
                    a = max(0.06, 1.0 / self.N[s])
                    self.T[s] += a * (mk - self.T[s])
                else:
                    keep.append(item)
            self.pending = keep

        # target dynamics
        self.target *= 0.95
        if new_fill is not None:
            s, p, q = new_fill
            g = max(-2.5, min(1.5, 6.0 * self._eff(s)))
            self.target += s * q * g

        if dpos == 0:
            self.idle += 1
        else:
            self.idle = 0
        if self.idle >= 5:
            lean = self._eff(1) - self._eff(-1)
            if lean > 0.02:
                self.target += 2.0
            elif lean < -0.02:
                self.target -= 2.0
            else:
                self.target += 2.0 if (step // 5) % 2 == 0 else -2.0

        self.target = max(-self.pos_cap, min(self.pos_cap, self.target))

        orders = []
        mkt = 0
        diff = int(round(self.target)) - pos
        if abs(diff) >= 1:
            q = min(abs(diff), 8, self.max_q)
            if diff > 0:
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
                mkt = q
            else:
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                mkt = -q

        # passive quotes
        self.last_bid = None
        self.last_bq = 0
        self.last_ask = None
        self.last_aq = 0
        if bb is not None and ba is not None and ba > bb:
            st = int(round((ba - bb) / self.tick))
            bid_px, ask_px = bb, ba
            if st >= 3:
                bid_px = bb + self.tick
                ask_px = ba - self.tick
            elif st == 2:
                if step % 2 == 0:
                    bid_px = bb + self.tick
                else:
                    ask_px = ba - self.tick
            bid_px = self._rp(bid_px)
            ask_px = self._rp(ask_px)
            qq = min(self.quote_q, self.max_q)
            proj = pos + mkt
            if mkt <= 0 and proj + qq <= self.pos_cap and len(orders) < self.max_orders:
                orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": int(qq)})
                self.last_bid = bid_px
                self.last_bq = qq
            if mkt >= 0 and proj - qq >= -self.pos_cap and len(orders) < self.max_orders:
                orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": int(qq)})
                self.last_ask = ask_px
                self.last_aq = qq

        self.last_mkt = mkt
        self.prev_pos = pos
        return orders
