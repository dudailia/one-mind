# Strategy: Opens directional positions from a blend of trade-flow imbalance, order-book imbalance and medium-horizon momentum, builds them in tranches, holds them for a random 15-45 step horizon while resizing with conviction, and then unwinds in tranches.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.flow_ema = 0.0
        self.absflow_ema = 1e-9
        self.prev_trade_count = 0
        self.prev_last_trades = None

        self.phase = "flat"          # flat, build, hold, exit
        self.side = 0
        self.entry_step = 0
        self.horizon = 30
        self.base_size = 0
        self.flat_since = 0
        self.last_trade_step = -10
        self.jitter_sign = 1
        self.last_pos = 0

    # ---------- helpers ----------
    def _new_flow(self, prices, vols):
        # estimate signed volume that is new since the last call
        if not vols:
            return 0.0
        n = len(vols)
        if self.prev_last_trades is None:
            k = n
        else:
            k = n
            pt = self.prev_last_trades
            m = len(pt)
            # find overlap: largest shift s where old tail matches new head
            for s in range(0, n + 1):
                cnt = min(m, n - s) if s < n else 0
                if cnt <= 0:
                    k = n
                    break
                ok = True
                for i in range(cnt):
                    if pt[m - cnt + i] != (prices[i + 0], vols[i + 0]) if s == 0 else None:
                        ok = False
                        break
                if ok:
                    k = n - cnt
                    break
            # fallback simpler approach if the above failed weirdly
            if k < 0 or k > n:
                k = n
        self.prev_last_trades = list(zip(prices, vols))
        if k <= 0:
            return 0.0
        return float(sum(vols[-k:]))

    def _signal(self, obs):
        mids = self.mids
        # medium horizon momentum z-score
        mom = 0.0
        if len(mids) >= 25:
            arr = np.array(mids[-60:], dtype=float)
            d = np.diff(arr)
            sd = float(np.std(d)) if len(d) > 2 else 0.0
            if sd > 1e-9:
                ret = arr[-1] - arr[-21]
                mom = ret / (sd * math.sqrt(20.0))
        # trade flow imbalance (EMA of signed flow / EMA of abs flow)
        flow = self.flow_ema / max(self.absflow_ema, 1e-9)
        # book imbalance over top levels
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = sum(q for _, q in bids[:5]) if bids else 0.0
        aq = sum(q for _, q in asks[:5]) if asks else 0.0
        book = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0
        s = 0.9 * math.tanh(mom / 1.5) + 1.0 * flow + 0.5 * book
        return s

    def _market(self, side, qty):
        orders = []
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_qty)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            qty -= q
        return orders

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        mid = obs.get("mid")
        pos = int(obs.get("position", 0))
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if mid is None or not (isinstance(mid, (int, float))) or not math.isfinite(mid):
            if bb is not None and ba is not None:
                mid = 0.5 * (bb + ba)
            elif self.mids:
                mid = self.mids[-1]
            else:
                return []
        self.mids.append(float(mid))
        if len(self.mids) > 200:
            self.mids = self.mids[-200:]

        if pos != self.last_pos:
            self.last_trade_step = step
        self.last_pos = pos

        # update flow EMAs from new trades only (approx: compare with last call)
        prices = list(obs.get("trade_prices") or [])
        vols = list(obs.get("trade_volumes") or [])
        new_flow, new_abs = 0.0, 0.0
        if vols:
            if self.prev_last_trades is None:
                take = vols[-5:]
            else:
                # match the previous tail inside the current list
                prev = self.prev_last_trades
                take = vols
                L = min(len(prev), 10)
                if L > 0:
                    tail = prev[-L:]
                    cur = list(zip(prices, vols))
                    idx = -1
                    for j in range(len(cur) - L, -1, -1):
                        if cur[j:j + L] == tail:
                            idx = j + L
                            break
                    take = vols[idx:] if idx >= 0 else vols[-5:]
            new_flow = float(sum(take))
            new_abs = float(sum(abs(v) for v in take))
            self.prev_last_trades = list(zip(prices, vols))[-10:]
        a = 2.0 / (15.0 + 1.0)
        self.flow_ema = (1 - a) * self.flow_ema + a * new_flow
        self.absflow_ema = (1 - a) * self.absflow_ema + a * new_abs

        sig = self._signal(obs)
        conf = min(1.0, abs(sig) / 1.2)

        # ---------- state machine ----------
        if self.phase == "flat":
            idle = step - self.flat_since
            thresh = max(0.15, 0.6 - 0.08 * idle)
            if len(self.mids) >= 10 and abs(sig) > thresh:
                self.side = 1 if sig > 0 else -1
                self.phase = "build"
                self.entry_step = step
                self.horizon = int(np.random.randint(15, 46))
                self.base_size = int(min(self.max_pos, 40 + 60 * conf))
        if self.phase in ("build", "hold"):
            age = step - self.entry_step
            reversal = (self.side * sig) < -0.7
            if age >= self.horizon or (reversal and age >= 8):
                self.phase = "exit"
            elif self.phase == "build" and self.side * pos >= self.base_size - 2:
                self.phase = "hold"
        if self.phase == "exit" and pos == 0:
            self.phase = "flat"
            self.side = 0
            self.flat_since = step

        # ---------- target ----------
        if self.phase == "flat":
            target = 0
            ramp = 25
        elif self.phase == "build":
            target = self.side * self.base_size
            ramp = 15
        elif self.phase == "hold":
            scale = 0.55 + 0.45 * max(0.0, min(1.0, (self.side * sig + 0.3) / 1.2))
            target = int(round(self.side * self.base_size * scale))
            ramp = 10
        else:  # exit
            target = 0
            ramp = 20

        target = max(-self.max_pos, min(self.max_pos, target))
        delta = target - pos
        if abs(delta) > ramp:
            delta = ramp if delta > 0 else -ramp

        # keep active: if nothing traded recently, nudge position slightly
        if delta == 0 and step - self.last_trade_step >= 2:
            nudge = 3 * self.jitter_sign
            self.jitter_sign = -self.jitter_sign
            if self.phase == "flat":
                # small probe in the direction of the current signal
                nudge = 3 if sig >= 0 else -3
            if abs(pos + nudge) <= self.max_pos:
                delta = nudge

        orders = []
        if delta > 0:
            orders += self._market("buy", delta)
        elif delta < 0:
            orders += self._market("sell", -delta)

        # passive quote on the side that moves us toward the target, for cheaper fills
        if len(orders) < self.max_orders and bb is not None and ba is not None:
            rem = target - (pos + delta)
            if rem > 0 and pos + delta + 5 <= self.max_pos:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(float(bb), 2), "qty": int(min(5, rem, self.max_qty))})
            elif rem < 0 and pos + delta - 5 >= -self.max_pos:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(float(ba), 2), "qty": int(min(5, -rem, self.max_qty))})
        return orders
