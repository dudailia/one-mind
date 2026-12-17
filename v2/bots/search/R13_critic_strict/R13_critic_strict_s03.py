# Strategy: Short-horizon order-flow absorption fader that bets against recent signed trade flow when that flow fails to move the price, smooths the target over a few steps, strips out any exposure to the slow 240-step price-deviation factor by running regression, and trades toward the target every step with joining or crossing limit orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.W = 20                 # trade window for flow / absorption
        self.mids = []              # mid history for slow-factor proxy
        self.ref_hist = []          # band reference estimate
        self.last_pos = 0
        self.idle = 0
        self.smooth = 0.0
        # running regression of raw signal on slow z-score factor
        self.a = 0.02
        self.mx = 0.0
        self.my = 0.0
        self.vxx = 1.0
        self.cxy = 0.0
        self.nreg = 0
        self.flip = 1

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _band(self, p):
        if self.ref_hist:
            ref = float(np.mean(self.ref_hist))
            p = min(max(p, ref * 0.955), ref * 1.045)
        return self._rp(p)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _raw_signal(self, tp, tv):
        n = min(len(tp), len(tv))
        if n < 8:
            return 0.0
        w = min(self.W, n)
        tpa = np.asarray(tp[-n:], dtype=float)
        tva = np.asarray(tv[-n:], dtype=float)
        av = np.abs(tva)
        base = av.mean() + 1e-9
        F = tva[-w:].sum()
        f_norm = F / (base * math.sqrt(w))
        if abs(f_norm) < 1e-9:
            return 0.0
        d = np.diff(tpa)
        sig = float(np.std(d)) + self.tick
        expected = sig * math.sqrt(w)
        dp = tpa[-1] - tpa[-w]
        eff = dp * (1.0 if F > 0 else -1.0) / expected
        absorption = min(max((1.0 - eff) / 2.0, 0.0), 1.0)
        raw = -math.tanh(f_norm) * absorption * 2.0
        return min(max(raw, -1.0), 1.0)

    def _tick(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0))
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []

        mid = obs.get("mid")
        if mid is None or not (mid == mid) or mid <= 0:
            if tp:
                mid = float(tp[-1])
            elif self.mids:
                mid = self.mids[-1]
            else:
                return []
        mid = float(mid)

        self.ref_hist.append(float(tp[-1]) if tp else mid)
        if len(self.ref_hist) > 300:
            self.ref_hist.pop(0)
        self.mids.append(mid)
        if len(self.mids) > 240:
            self.mids.pop(0)

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        raw = self._raw_signal(tp, tv)

        # --- remove exposure to the slow 240-step deviation factor ---
        if len(self.mids) >= 60:
            arr = np.asarray(self.mids, dtype=float)
            sd = float(arr.std()) + 1e-9
            z = (mid - float(arr.mean())) / sd
            a = self.a
            self.mx += a * (z - self.mx)
            self.my += a * (raw - self.my)
            dx = z - self.mx
            dy = raw - self.my
            self.vxx += a * (dx * dx - self.vxx)
            self.cxy += a * (dx * dy - self.cxy)
            self.nreg += 1
            if self.nreg > 20 and self.vxx > 1e-6:
                beta = self.cxy / self.vxx
                beta = min(max(beta, -1.0), 1.0)
                raw = raw - beta * dx
        raw = min(max(raw, -1.0), 1.0)

        self.smooth += 0.3 * (raw - self.smooth)
        target = int(round(self.smooth * 0.8 * self.max_pos))
        target = min(max(target, -self.max_pos), self.max_pos)
        diff = target - pos

        nudge = False
        if diff == 0 and self.idle >= 2:
            if self.smooth * self.max_pos * 0.8 > pos:
                diff = 1
            elif self.smooth * self.max_pos * 0.8 < pos:
                diff = -1
            else:
                diff = self.flip
                self.flip = -self.flip
            if abs(pos + diff) > self.max_pos:
                diff = -diff
            nudge = True

        if diff == 0:
            return []

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not bb or bb <= 0:
            bb = bids[0][0] if bids else mid - tick
        if not ba or ba <= 0:
            ba = asks[0][0] if asks else mid + tick
        bb, ba = float(bb), float(ba)
        if ba <= bb:
            ba = bb + tick
        spread = ba - bb

        side = "buy" if diff > 0 else "sell"
        need = abs(diff)
        need = min(need, self.max_pos - pos) if side == "buy" else min(need, self.max_pos + pos)
        if need <= 0:
            return []

        orders = []
        aggressive = need >= 8 or self.idle >= 2 or nudge
        if aggressive:
            px = ba if side == "buy" else bb
            q_cross = min(need, self.max_qty) if not nudge else 1
            orders.append({"side": side, "type": "limit", "price": self._band(px), "qty": int(q_cross)})
            need -= q_cross
        if need > 0:
            if spread > 2 * tick:
                ppx = bb + tick if side == "buy" else ba - tick
            else:
                ppx = bb if side == "buy" else ba
            ppx = self._band(ppx)
            n = 0
            while need > 0 and len(orders) < min(self.max_orders, 3) and n < 2:
                q = min(need, self.max_qty)
                orders.append({"side": side, "type": "limit", "price": ppx, "qty": int(q)})
                need -= q
                n += 1
        return orders
