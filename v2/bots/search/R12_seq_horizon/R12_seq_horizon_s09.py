# Strategy: Long-horizon "informed-print divergence" trader that targets a position from the slow-smoothed gap between large-trade and small-trade signed flow (following big prints, fading small ones), tilted by deep-book (levels 3-5) liquidity imbalance relative to its own long baseline, and walks toward that target in 1-2 share steps so that positions are held for roughly 300-1500 steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))

        self.prev_trades = None
        self.size_hist = []
        self.size_cap = 3000
        self.large_thr = None

        # Slow flow EMAs (~400-step memory)
        self.a_flow = 1.0 / 400.0
        self.eL = 0.0
        self.eAL = 0.0
        self.eS = 0.0
        self.eAS = 0.0
        self.eD2 = 0.0
        self.a_var = 1.0 / 1500.0

        # Deep-book imbalance EMAs
        self.eI = 0.0
        self.baseI = 0.0
        self.eI2 = 0.0
        self.a_imb = 1.0 / 300.0
        self.a_base = 1.0 / 3000.0

        self.base_target = 0
        self.hyst = 6
        self.warmup = 150
        self.max_target = 85

    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        self.prev_trades = cur
        if prev is None:
            return cur
        n = len(cur)
        lp = len(prev)
        for k in range(0, lp + 1):
            overlap = lp - k
            if overlap > n:
                continue
            if overlap == 0:
                return cur
            if prev[k:] == cur[:overlap]:
                return cur[overlap:]
        return cur

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        prices = obs.get("trade_prices", []) or []
        vols = obs.get("trade_volumes", []) or []

        new = self._new_trades([float(p) for p in prices], [float(v) for v in vols])

        # Maintain trade-size distribution for large/small classification
        for _, v in new:
            av = abs(v)
            if av > 0:
                self.size_hist.append(av)
        if len(self.size_hist) > self.size_cap:
            self.size_hist = self.size_hist[-self.size_cap:]
        if len(self.size_hist) >= 50 and (self.large_thr is None or step % 25 == 0):
            self.large_thr = float(np.percentile(np.asarray(self.size_hist), 70.0))

        L = 0.0
        S = 0.0
        if self.large_thr is not None:
            for _, v in new:
                if abs(v) > self.large_thr:
                    L += v
                else:
                    S += v

        a = self.a_flow
        self.eL += a * (L - self.eL)
        self.eAL += a * (abs(L) - self.eAL)
        self.eS += a * (S - self.eS)
        self.eAS += a * (abs(S) - self.eAS)
        nL = self.eL / (self.eAL + 1e-9)
        nS = self.eS / (self.eAS + 1e-9)
        D = nL - nS
        self.eD2 += self.a_var * (D * D - self.eD2)
        zD = D / math.sqrt(self.eD2 + 1e-6)

        # Deep book (levels 3-5) imbalance vs its own long baseline
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []
        B = sum(float(q) for _, q in bids[2:5])
        A = sum(float(q) for _, q in asks[2:5])
        zI = 0.0
        if B + A > 0:
            imb = (B - A) / (B + A)
            self.eI += self.a_imb * (imb - self.eI)
            self.baseI += self.a_base * (imb - self.baseI)
            dI = self.eI - self.baseI
            self.eI2 += self.a_var * (dI * dI - self.eI2)
            zI = dI / math.sqrt(self.eI2 + 1e-6)

        score = 0.75 * max(-4.0, min(4.0, zD)) + 0.35 * max(-4.0, min(4.0, zI))
        raw = self.max_target * math.tanh(0.55 * score)

        if step < self.warmup:
            self.base_target = 0
        elif abs(raw - self.base_target) > self.hyst:
            self.base_target = int(round(raw))

        # Small inventory breathing keeps execution active without changing the regime
        dither = 2 if (step // 4) % 2 == 0 else -2
        target = max(-self.max_pos, min(self.max_pos, self.base_target + dither))

        gap = target - pos
        if gap == 0:
            return []
        qty = min(2, abs(gap), self.max_qty)
        if qty <= 0:
            return []
        side = "buy" if gap > 0 else "sell"
        return [{"side": side, "type": "market", "qty": int(qty)}]
