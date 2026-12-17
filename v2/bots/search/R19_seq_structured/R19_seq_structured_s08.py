# Strategy: Fades the part of the recent ~12-step mid move that signed trade flow does not explain (the residual after a rolling price-impact regression of mid changes on per-step net aggressor volume), holding positions for roughly 8-30 steps and resizing every step toward the fitted mispricing.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_trades = []
        self.prev_mid = None
        self.d_hist = []      # per-step mid changes
        self.f_hist = []      # per-step net signed aggressor volume
        self.reg_window = 120
        self.sig_window = 12
        self.warmup = 30
        self.z_smooth = 0.0

    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        self.prev_trades = cur
        if not prev:
            return cur
        lp, lc = len(prev), len(cur)
        # find the largest overlap: prev[s:] == cur[:lp-s]
        for s in range(lp + 1):
            k = lp - s
            if k > lc:
                continue
            if k == 0:
                return cur
            if prev[s:] == cur[:k]:
                return cur[k:]
        return cur

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        prices = obs.get("trade_prices") or []
        vols = obs.get("trade_volumes") or []

        new = self._new_trades(list(prices), list(vols))
        flow = 0.0
        for _, v in new:
            try:
                flow += float(v)
            except Exception:
                pass

        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []

        if self.prev_mid is not None:
            self.d_hist.append(mid - self.prev_mid)
            self.f_hist.append(flow)
            if len(self.d_hist) > self.reg_window:
                self.d_hist.pop(0)
                self.f_hist.pop(0)
        self.prev_mid = mid

        n = len(self.d_hist)
        if n < self.warmup:
            return []

        d = np.asarray(self.d_hist, dtype=float)
        f = np.asarray(self.f_hist, dtype=float)

        # rolling price-impact coefficient (lambda) with light ridge
        ff = float(np.dot(f, f))
        fd = float(np.dot(f, d))
        lam = fd / (ff + 1e-9 + 0.05 * ff / max(n, 1))
        if lam < 0:
            lam = 0.0  # impact should not be negative; treat as no explanation

        resid_all = d - lam * f
        sigma = float(np.std(resid_all))
        if sigma <= 1e-9:
            sigma = self.tick

        W = min(self.sig_window, n)
        R = float(np.sum(resid_all[-W:]))
        z = -R / (sigma * math.sqrt(W))

        # light smoothing to control churn but keep responsiveness
        self.z_smooth = 0.6 * self.z_smooth + 0.4 * z
        s = math.tanh(self.z_smooth / 1.3)
        target = int(round(s * self.max_pos))
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        if abs(diff) < 3:
            return []

        orders = []
        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)
        n_orders = 0
        max_chunks = min(self.max_orders, 3)

        bb = best_bid if (best_bid is not None and np.isfinite(best_bid) and best_bid > 0) else None
        ba = best_ask if (best_ask is not None and np.isfinite(best_ask) and best_ask > 0) else None

        while remaining > 0 and n_orders < max_chunks:
            q = min(remaining, self.max_qty)
            if remaining > 25 or (side == "buy" and ba is None) or (side == "sell" and bb is None):
                if (side == "buy" and ba is None) or (side == "sell" and bb is None):
                    orders.append({"side": side, "type": "market", "qty": int(q)})
                else:
                    orders.append({"side": side, "type": "market", "qty": int(q)})
            else:
                px = ba if side == "buy" else bb
                px = round(round(px / self.tick) * self.tick, 2)
                orders.append({"side": side, "type": "limit", "price": float(px), "qty": int(q)})
            remaining -= q
            n_orders += 1
            if abs(diff) <= 25:
                break

        return orders
