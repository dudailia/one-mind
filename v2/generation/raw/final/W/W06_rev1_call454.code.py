# Strategy: Book-event order-flow-imbalance trader that measures multi-level queue additions and cancellations (Cont-style OFI) each step, smooths them over a ~3-step horizon, strips out the part explained by the mid's recent 10-step move, and holds a short-lived position in the direction of the remaining unexplained book pressure.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_bids = None
        self.prev_asks = None
        self.levels = 3
        self.level_w = [1.0, 0.6, 0.35]

        self.depth_ewma = None
        self.ofi_fast = 0.0
        self.a_fast = 0.35
        self.ofi_var = None

        self.mids = []
        self.ret_var = None

        # Running moments for orthogonalising OFI against 10-step return
        self.m_xy = 0.0
        self.m_yy = 1.0
        self.a_orth = 0.01

        self.sig_var = None
        self.target_scale = 0.45 * self.max_pos
        self.warmup = 30

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _level_ofi(self, bp, bq, pbp, pbq, ap, aq, pap, paq):
        e = 0.0
        if bp >= pbp:
            e += bq
        if bp <= pbp:
            e -= pbq
        if ap <= pap:
            e -= aq
        if ap >= pap:
            e += paq
        return e

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = obs.get("mid")
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        bids = list(obs.get("bids", []) or [])
        asks = list(obs.get("asks", []) or [])

        if mid is None or not math.isfinite(mid):
            return []

        self.mids.append(mid)
        if len(self.mids) > 11:
            self.mids.pop(0)

        # ---- multi-level order flow imbalance ----
        ofi = 0.0
        depth = 0.0
        if self.prev_bids is not None and self.prev_asks is not None:
            n = min(self.levels, len(bids), len(asks),
                    len(self.prev_bids), len(self.prev_asks))
            for i in range(n):
                bp, bq = float(bids[i][0]), float(bids[i][1])
                ap, aq = float(asks[i][0]), float(asks[i][1])
                pbp, pbq = float(self.prev_bids[i][0]), float(self.prev_bids[i][1])
                pap, paq = float(self.prev_asks[i][0]), float(self.prev_asks[i][1])
                ofi += self.level_w[i] * self._level_ofi(bp, bq, pbp, pbq, ap, aq, pap, paq)
        for i in range(min(self.levels, len(bids), len(asks))):
            depth += self.level_w[i] * (float(bids[i][1]) + float(asks[i][1]))
        self.prev_bids = bids
        self.prev_asks = asks

        if depth > 0:
            self.depth_ewma = depth if self.depth_ewma is None else 0.97 * self.depth_ewma + 0.03 * depth
        norm = self.depth_ewma if self.depth_ewma and self.depth_ewma > 0 else 1.0
        x_raw = ofi / norm

        self.ofi_fast = (1 - self.a_fast) * self.ofi_fast + self.a_fast * x_raw
        sq = self.ofi_fast * self.ofi_fast
        self.ofi_var = max(sq, 1e-6) if self.ofi_var is None else 0.98 * self.ofi_var + 0.02 * sq
        x = self.ofi_fast / math.sqrt(max(self.ofi_var, 1e-9))

        # ---- 10-step mid return (to be removed from the signal) ----
        if len(self.mids) >= 11:
            r10 = self.mids[-1] - self.mids[0]
        else:
            r10 = 0.0
        self.ret_var = max(r10 * r10, self.tick ** 2) if self.ret_var is None else \
            0.98 * self.ret_var + 0.02 * r10 * r10
        y = r10 / math.sqrt(max(self.ret_var, 1e-10))

        a = self.a_orth
        self.m_xy = (1 - a) * self.m_xy + a * x * y
        self.m_yy = (1 - a) * self.m_yy + a * y * y
        beta = self.m_xy / (self.m_yy + 1e-9)
        s = x - beta * y

        s2 = s * s
        self.sig_var = max(s2, 1e-4) if self.sig_var is None else 0.98 * self.sig_var + 0.02 * s2
        z = s / math.sqrt(max(self.sig_var, 1e-9))

        step = int(obs.get("step", 0))
        if step < self.warmup:
            target = 0.0
        else:
            target = self.target_scale * math.tanh(z / 1.2)

        target = int(round(max(-self.max_pos, min(self.max_pos, target))))
        gap = target - pos
        if gap == 0:
            return []

        side = "buy" if gap > 0 else "sell"
        qty = min(abs(gap), self.max_qty)
        orders = []

        valid_book = (best_bid is not None and best_ask is not None
                      and math.isfinite(best_bid) and math.isfinite(best_ask)
                      and best_ask > best_bid)

        if abs(gap) >= 3 or not valid_book:
            orders.append({"side": side, "type": "market", "qty": int(qty)})
            rem = abs(gap) - qty
            if rem > 0 and valid_book and len(orders) < self.max_orders:
                q2 = min(rem, self.max_qty)
                px = best_bid if side == "buy" else best_ask
                orders.append({"side": side, "type": "limit",
                               "price": self._round(px), "qty": int(q2)})
        else:
            sp_ticks = int(round((best_ask - best_bid) / self.tick))
            if side == "buy":
                px = best_bid + (self.tick if sp_ticks > 1 else 0.0)
            else:
                px = best_ask - (self.tick if sp_ticks > 1 else 0.0)
            orders.append({"side": side, "type": "limit",
                           "price": self._round(px), "qty": int(qty)})

        return orders[: self.max_orders]
