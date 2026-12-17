# Strategy: Multi-level order-flow-imbalance trend follower that accumulates signed changes in visible bid/ask depth (orders added/cancelled at each of the top 5 levels) into slow and fast normalized EMAs, steers toward a position that typically persists 50-300 steps, and trades toward it incrementally with marketable limits under a volatility-scaled adverse-move stop.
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
        self.level_w = [1.0, 0.8, 0.6, 0.45, 0.35]

        self.avg_depth = None
        self.fast = 0.0
        self.slow = 0.0
        self.var_fast = None
        self.var_slow = None
        self.n_obs = 0

        self.prev_mid = None
        self.vol_short = None
        self.vol_long = None
        self.avg_spread = None

        self.prev_pos = 0
        self.prev_cash = None
        self.avg_cost = None

        self.block_dir = 0
        self.block_left = 0

    # ---------- depth-change (OFI) computation ----------
    def _level_ofi(self, pb, pbq, nb, nbq, pa, paq, na, naq):
        # bid contribution
        if nb > pb + 1e-9:
            eb = nbq
        elif nb < pb - 1e-9:
            eb = -pbq
        else:
            eb = nbq - pbq
        # ask contribution
        if na < pa - 1e-9:
            ea = naq
        elif na > pa + 1e-9:
            ea = -paq
        else:
            ea = naq - paq
        return eb - ea

    def _ofi(self, bids, asks):
        if self.prev_bids is None or self.prev_asks is None:
            return 0.0
        L = min(len(bids), len(asks), len(self.prev_bids), len(self.prev_asks), 5)
        total = 0.0
        for i in range(L):
            pb, pbq = self.prev_bids[i]
            nb, nbq = bids[i]
            pa, paq = self.prev_asks[i]
            na, naq = asks[i]
            total += self.level_w[i] * self._level_ofi(
                float(pb), float(pbq), float(nb), float(nbq),
                float(pa), float(paq), float(na), float(naq))
        return total

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        bids = list(obs.get("bids") or [])
        asks = list(obs.get("asks") or [])
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        mid = float(obs.get("mid", 0.0))

        # ---- infer fills for average cost tracking ----
        if self.prev_cash is not None:
            dpos = pos - self.prev_pos
            if dpos != 0:
                px = -(cash - self.prev_cash) / dpos
                if not (px > 0 and math.isfinite(px)):
                    px = mid
                if pos == 0:
                    self.avg_cost = None
                elif self.prev_pos == 0 or (self.prev_pos > 0) != (pos > 0):
                    self.avg_cost = px
                elif abs(pos) > abs(self.prev_pos):
                    old = self.avg_cost if self.avg_cost is not None else px
                    self.avg_cost = (old * abs(self.prev_pos) + px * abs(dpos)) / abs(pos)
        self.prev_pos = pos
        self.prev_cash = cash

        if not bids or not asks or mid <= 0:
            self.prev_bids = bids if bids else None
            self.prev_asks = asks if asks else None
            return []

        best_bid = float(bids[0][0])
        best_ask = float(asks[0][0])
        spread = max(best_ask - best_bid, self.tick)

        # ---- volatility / spread trackers ----
        if self.prev_mid is not None:
            dm = abs(mid - self.prev_mid)
            if self.vol_short is None:
                self.vol_short = dm
                self.vol_long = dm
            else:
                self.vol_short += (dm - self.vol_short) / 20.0
                self.vol_long += (dm - self.vol_long) / 300.0
        self.prev_mid = mid
        if self.avg_spread is None:
            self.avg_spread = spread
        else:
            self.avg_spread += (spread - self.avg_spread) / 100.0

        # ---- depth-change signal ----
        depth = sum(float(q) for _, q in bids[:5]) + sum(float(q) for _, q in asks[:5])
        nlev = max(1, min(len(bids), 5) + min(len(asks), 5))
        per_level = depth / nlev
        if self.avg_depth is None:
            self.avg_depth = max(per_level, 1.0)
        else:
            self.avg_depth += (per_level - self.avg_depth) / 200.0

        ofi = self._ofi(bids, asks)
        self.prev_bids = bids
        self.prev_asks = asks

        x = ofi / max(self.avg_depth, 1.0)
        x = max(-6.0, min(6.0, x))

        self.fast += (x - self.fast) / 15.0
        self.slow += (x - self.slow) / 120.0
        self.n_obs += 1

        if self.var_fast is None:
            self.var_fast = self.fast * self.fast + 1e-6
            self.var_slow = self.slow * self.slow + 1e-6
        else:
            self.var_fast += (self.fast * self.fast - self.var_fast) / 400.0
            self.var_slow += (self.slow * self.slow - self.var_slow) / 800.0

        if self.n_obs < 25:
            return []

        zs = self.slow / math.sqrt(self.var_slow + 1e-9)
        zf = self.fast / math.sqrt(self.var_fast + 1e-9)

        core = 0.78 * self.max_pos * math.tanh(0.75 * zs)
        overlay = 0.22 * self.max_pos * math.tanh(0.6 * zf)
        target = core + overlay

        # ---- volatility scaling (risk control) ----
        if self.vol_short is not None and self.vol_short > 0 and self.vol_long is not None:
            vscale = self.vol_long / self.vol_short
            vscale = max(0.4, min(1.0, vscale))
            target *= vscale

        # ---- adverse-move stop ----
        if pos != 0 and self.avg_cost is not None and self.vol_long is not None:
            sgn = 1 if pos > 0 else -1
            adverse = (mid - self.avg_cost) * sgn
            limit = max(8 * self.tick, 3.0 * self.avg_spread,
                        3.5 * self.vol_long * math.sqrt(60.0))
            if adverse < -limit and self.block_left <= 0:
                self.block_dir = sgn
                self.block_left = 40
        if self.block_left > 0:
            self.block_left -= 1
            cap = 0.2 * self.max_pos
            if self.block_dir > 0 and target > cap:
                target = cap
            elif self.block_dir < 0 and target < -cap:
                target = -cap
            if self.block_left == 0:
                self.block_dir = 0

        tgt = int(round(max(-self.max_pos, min(self.max_pos, target))))
        delta = tgt - pos
        if delta == 0:
            return []

        orders = []
        remaining = abs(delta)
        # wide-spread protection: if spread unusually wide, be less aggressive
        wide = spread > 3.0 * max(self.avg_spread, self.tick)
        n = 0
        while remaining > 0 and n < min(self.max_orders, 3):
            q = min(remaining, self.max_qty)
            if delta > 0:
                px = best_bid + self.tick if wide else best_ask
                px = min(px, best_ask)
                orders.append({"side": "buy", "type": "limit",
                               "price": round(px, 2), "qty": int(q)})
            else:
                px = best_ask - self.tick if wide else best_bid
                px = max(px, best_bid)
                orders.append({"side": "sell", "type": "limit",
                               "price": round(px, 2), "qty": int(q)})
            remaining -= q
            n += 1
            if abs(delta) <= self.max_qty:
                break
            if n >= 2:
                break
        return orders
