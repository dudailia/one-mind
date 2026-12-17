# Strategy: Price-impact residual fader that estimates online a Kyle-lambda (mid change per unit of new signed trade volume), isolates the part of each mid move NOT explained by trade flow (quote-driven repricing), and takes a smoothed contrarian position against accumulated unexplained moves, orthogonalized online against short-return momentum and a long-EWMA mean-reversion z-score.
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
        self.mids = []

        # Kyle-lambda online regression (dm on flow), exponentially weighted
        self.lam_decay = 0.98
        self.sxy = 0.0
        self.sxx = 1e-6
        self.lam = 0.0

        # residual normalization
        self.res_var = 1e-6
        self.step_var = 1e-6

        # smoothed unexplained-move signal
        self.sig = 0.0
        self.sig_alpha = 0.15

        # long EWMA anchor
        self.ema = None
        self.ema_alpha = 0.01
        self.dev_var = 1e-6

        # online orthogonalization: sig ~ beta . [r3z, ez]
        self.ortho_decay = 0.99
        self.A = np.eye(2) * 1.0
        self.b = np.zeros(2)

        # normalization of residualized signal
        self.out_var = 1.0

        self.idle = 0
        self.last_pos = 0
        self.dither = 0.0

    def _count_new(self, cur):
        prev = self.prev_trades
        n = len(cur)
        if not prev:
            return n
        lp = len(prev)
        for k in range(0, lp + 1):
            overlap = lp - k
            if overlap > n:
                continue
            if overlap == 0:
                return n
            if prev[k:] == cur[:overlap]:
                return n - overlap
        return n

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0) or 0.0)
        best_bid = float(obs.get("best_bid", mid) or mid)
        best_ask = float(obs.get("best_ask", mid) or mid)
        spread = float(obs.get("spread", best_ask - best_bid) or 0.0)
        pos = int(obs.get("position", 0))
        tp = obs.get("trade_prices", []) or []
        tv = obs.get("trade_volumes", []) or []
        if mid <= 0 or not math.isfinite(mid):
            return []

        cur = list(zip([float(p) for p in tp], [float(v) for v in tv]))
        nnew = self._count_new(cur) if cur else 0
        flow = 0.0
        if nnew > 0:
            for _, v in cur[-nnew:]:
                flow += v
        self.prev_trades = cur

        # long EWMA anchor
        if self.ema is None:
            self.ema = mid
        dev = mid - self.ema
        self.dev_var = 0.99 * self.dev_var + 0.01 * dev * dev
        self.ema += self.ema_alpha * (mid - self.ema)
        ez = dev / math.sqrt(self.dev_var + 1e-12)

        self.mids.append(mid)
        if len(self.mids) > 10:
            self.mids.pop(0)

        if self.prev_mid is not None:
            dm = mid - self.prev_mid
            self.step_var = 0.98 * self.step_var + 0.02 * dm * dm

            # predict with old lambda, then update
            resid = dm - self.lam * flow
            self.sxy = self.lam_decay * self.sxy + flow * dm
            self.sxx = self.lam_decay * self.sxx + flow * flow
            self.lam = max(0.0, self.sxy / (self.sxx + 1e-9))

            self.res_var = 0.98 * self.res_var + 0.02 * resid * resid
            rn = resid / math.sqrt(self.res_var + 1e-12)
            rn = max(-4.0, min(4.0, rn))
            self.sig = (1 - self.sig_alpha) * self.sig + self.sig_alpha * rn
        self.prev_mid = mid

        # short-return momentum feature
        if len(self.mids) >= 4:
            r3 = self.mids[-1] - self.mids[-4]
            r3z = r3 / (math.sqrt(self.step_var * 3.0) + 1e-12)
        else:
            r3z = 0.0
        r3z = max(-5.0, min(5.0, r3z))
        ez = max(-5.0, min(5.0, ez))

        x = np.array([r3z, ez])
        self.A = self.ortho_decay * self.A + np.outer(x, x) + np.eye(2) * 0.01
        self.b = self.ortho_decay * self.b + x * self.sig
        try:
            beta = np.linalg.solve(self.A, self.b)
        except Exception:
            beta = np.zeros(2)
        s_res = self.sig - float(beta @ x)
        self.out_var = 0.98 * self.out_var + 0.02 * s_res * s_res
        z = s_res / math.sqrt(self.out_var + 1e-9)

        # small random dither so the book of targets keeps moving
        self.dither = 0.9 * self.dither + 0.1 * np.random.randn()

        step = int(obs.get("step", 0))
        if step < 20:
            target = int(round(10.0 * self.dither))
        else:
            target = int(round(-70.0 * math.tanh(z / 1.2) + 8.0 * self.dither))
        target = max(-self.max_pos, min(self.max_pos, target))

        # idle tracking
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        diff = target - pos
        orders = []

        def clip_qty(q, side):
            q = min(int(q), self.max_qty)
            if side == "buy":
                q = min(q, self.max_pos - pos)
            else:
                q = min(q, self.max_pos + pos)
            return max(0, q)

        side = "buy" if diff > 0 else "sell"
        ad = abs(diff)

        if ad >= 8 or (self.idle >= 2 and ad >= 1):
            mq = clip_qty(max(2, ad // 2) if ad >= 8 else min(ad, 3), side)
            if mq > 0:
                orders.append({"side": side, "type": "market", "qty": mq})
            rem = ad - mq
        else:
            rem = ad

        if self.idle >= 2 and ad == 0:
            # forced activity: nudge toward zero / random direction
            fs = "sell" if pos > 0 else ("buy" if pos < 0 else ("buy" if np.random.rand() < 0.5 else "sell"))
            q = clip_qty(2, fs)
            if q > 0:
                orders.append({"side": fs, "type": "market", "qty": q})

        if rem > 0:
            improve = spread > 1.5 * self.tick
            if side == "buy":
                px = best_bid + (self.tick if improve else 0.0)
            else:
                px = best_ask - (self.tick if improve else 0.0)
            px = round(round(px / self.tick) * self.tick, 2)
            while rem > 0 and len(orders) < self.max_orders:
                q = clip_qty(rem, side)
                if q <= 0:
                    break
                orders.append({"side": side, "type": "limit", "price": px, "qty": q})
                rem -= q
                if len(orders) >= 3:
                    break

        return orders[: self.max_orders]
