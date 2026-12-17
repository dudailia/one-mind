# Strategy: Opens directional positions from a blend of trade-flow imbalance, order-book imbalance and medium-horizon momentum, builds them in tranches, holds for a 15-45 step horizon set by signal strength and volatility while resizing with conviction, and then unwinds in tranches.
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
        self.prev_tail = None

        self.phase = "flat"          # flat, build, hold, exit
        self.side = 0
        self.entry_step = 0
        self.horizon = 30
        self.base_size = 0
        self.flat_since = 0
        self.last_trade_step = -10
        self.last_pos = 0

    # ---------- helpers ----------
    def _update_flow(self, prices, vols):
        new_flow, new_abs = 0.0, 0.0
        if vols:
            cur = list(zip(prices, vols))
            if self.prev_tail is None:
                take = vols[-5:]
            else:
                tail = self.prev_tail
                L = len(tail)
                idx = -1
                if L > 0:
                    for j in range(len(cur) - L, -1, -1):
                        if cur[j:j + L] == tail:
                            idx = j + L
                            break
                take = vols[idx:] if idx >= 0 else vols[-5:]
            new_flow = float(sum(take))
            new_abs = float(sum(abs(v) for v in take))
            self.prev_tail = cur[-10:]
        a = 2.0 / (15.0 + 1.0)
        self.flow_ema = (1 - a) * self.flow_ema + a * new_flow
        self.absflow_ema = (1 - a) * self.absflow_ema + a * new_abs

    def _vol(self):
        if len(self.mids) < 10:
            return 0.0
        d = np.diff(np.array(self.mids[-60:], dtype=float))
        return float(np.std(d)) if len(d) > 2 else 0.0

    def _signal(self, obs):
        mids = self.mids
        mom = 0.0
        sd = self._vol()
        if len(mids) >= 25 and sd > 1e-9:
            ret = mids[-1] - mids[-21]
            mom = ret / (sd * math.sqrt(20.0))
        flow = self.flow_ema / max(self.absflow_ema, 1e-9)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = float(sum(q for _, q in bids[:5])) if bids else 0.0
        aq = float(sum(q for _, q in asks[:5])) if asks else 0.0
        book = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0
        s = 0.9 * math.tanh(mom / 1.5) + 1.0 * flow + 0.5 * book
        return s, book, flow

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
        if mid is None or not isinstance(mid, (int, float)) or not math.isfinite(mid):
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

        self._update_flow(list(obs.get("trade_prices") or []),
                          list(obs.get("trade_volumes") or []))

        sig, book, flow = self._signal(obs)
        conf = min(1.0, abs(sig) / 1.2)

        # ---------- state machine ----------
        if self.phase == "flat":
            idle = step - self.flat_since
            thresh = max(0.15, 0.6 - 0.08 * idle)
            if len(self.mids) >= 10 and abs(sig) > thresh:
                self.side = 1 if sig > 0 else -1
                self.phase = "build"
                self.entry_step = step
                # deterministic horizon: stronger, momentum-driven signals held longer;
                # high relative volatility shortens the hold
                sd = self._vol()
                spr = float(obs.get("spread") or 0.0)
                vol_ratio = sd / max(spr, self.tick) if sd > 0 else 1.0
                h = 15.0 + 30.0 * conf - 6.0 * max(0.0, min(2.0, vol_ratio - 1.0))
                self.horizon = int(max(15, min(45, round(h))))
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
            target, ramp = 0, 25
        elif self.phase == "build":
            target, ramp = self.side * self.base_size, 15
        elif self.phase == "hold":
            scale = 0.55 + 0.45 * max(0.0, min(1.0, (self.side * sig + 0.3) / 1.2))
            target = int(round(self.side * self.base_size * scale))
            ramp = 10
        else:
            target, ramp = 0, 20

        target = max(-self.max_pos, min(self.max_pos, target))
        delta = target - pos
        if abs(delta) > ramp:
            delta = ramp if delta > 0 else -ramp

        # keep active: when at target, lean with the instantaneous book/flow pressure
        if delta == 0 and step - self.last_trade_step >= 2:
            pressure = 0.6 * book + 0.4 * flow
            if self.phase == "flat":
                nudge = 3 if sig >= 0 else -3
            else:
                # add with confirming pressure, trim when pressure opposes the position
                nudge = 3 * self.side if self.side * pressure >= 0 else -3 * self.side
                cap = self.base_size + 10
                if abs(pos + nudge) > cap:
                    nudge = -nudge
            if abs(pos + nudge) <= self.max_pos:
                delta = nudge

        orders = []
        if delta > 0:
            orders += self._market("buy", delta)
        elif delta < 0:
            orders += self._market("sell", -delta)

        # passive quote toward the target for cheaper fills
        if len(orders) < self.max_orders and bb is not None and ba is not None:
            rem = target - (pos + delta)
            if rem > 0 and pos + delta + 5 <= self.max_pos:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(float(bb), 2), "qty": int(min(5, rem, self.max_qty))})
            elif rem < 0 and pos + delta - 5 >= -self.max_pos:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(float(ba), 2), "qty": int(min(5, -rem, self.max_qty))})
        return orders
