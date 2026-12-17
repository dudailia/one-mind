# Strategy: Long-memory volume-weighted anchor reversion that fades the mid's deviation from an exponentially decayed trade-VWAP only when a variance-ratio test says the market is in a mean-reverting regime, holding 300-1500 steps with hysteresis, adverse-stop and time-stop exits while resizing in small dithered steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # anchor (decayed trade VWAP)
        self.vw_decay = 1.0 - 1.0 / 1500.0
        self.vw_num = 0.0
        self.vw_den = 0.0
        self.prev_trades = []

        # volatility
        self.last_mid = None
        self.var1 = None
        self.mids = []
        self.mid_cap = 1300

        # regime
        self.vr = 1.0
        self.vr_k = 60

        # position state
        self.state = 0          # +1 long, -1 short, 0 flat
        self.entry_step = 0
        self.cooldown_until = 0
        self.base_tgt = 0.0     # base target (before dither)
        self.warmup = 300
        self.entry_z = 1.2
        self.stop_z = 4.0
        self.min_hold = 300
        self.max_hold = 1500
        self.phase = float(np.random.uniform(0, 2 * math.pi))

    # ---------- helpers ----------
    def _new_trade_count(self, prev, cur):
        n = len(cur)
        lp = len(prev)
        if lp == 0:
            return n
        for k in range(0, lp + 1):
            m = lp - k
            if m <= n and prev[k:] == cur[:m]:
                return n - m
        return n

    def _update_vr(self):
        if len(self.mids) < 400:
            self.vr = 1.0
            return
        lp = np.log(np.asarray(self.mids, dtype=float))
        r1 = np.diff(lp)
        v1 = float(np.var(r1))
        k = self.vr_k
        rk = lp[k:] - lp[:-k]
        vk = float(np.var(rk))
        if v1 <= 1e-14:
            self.vr = 1.0
        else:
            self.vr = vk / (k * v1)

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        mid = obs.get("mid", None)
        if mid is None or not (mid == mid) or mid <= 0:
            bb, ba = obs.get("best_bid"), obs.get("best_ask")
            if bb and ba and bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        mid = float(mid)

        # --- volatility ---
        if self.last_mid is not None and self.last_mid > 0:
            r = math.log(mid / self.last_mid)
            if self.var1 is None:
                self.var1 = r * r
            else:
                self.var1 += (r * r - self.var1) / 500.0
        self.last_mid = mid
        self.mids.append(mid)
        if len(self.mids) > self.mid_cap:
            del self.mids[: len(self.mids) - self.mid_cap]

        # --- decayed trade VWAP anchor ---
        tp = obs.get("trade_prices", []) or []
        tv = obs.get("trade_volumes", []) or []
        cur = list(zip([float(p) for p in tp], [float(v) for v in tv]))
        nnew = self._new_trade_count(self.prev_trades, cur)
        self.prev_trades = cur
        self.vw_num *= self.vw_decay
        self.vw_den *= self.vw_decay
        if nnew > 0:
            for p, v in cur[len(cur) - nnew:]:
                w = abs(v)
                if w > 0 and p > 0:
                    self.vw_num += p * w
                    self.vw_den += w
        if self.vw_den <= 0:
            self.vw_num += mid * 1e-3
            self.vw_den += 1e-3
        vwap = self.vw_num / self.vw_den

        if step % 20 == 0:
            self._update_vr()

        sigma = math.sqrt(self.var1) if self.var1 else 0.0
        sigma = max(sigma, 1e-5)
        z = (math.log(mid) - math.log(max(vwap, 1e-9))) / (sigma * math.sqrt(600.0))

        # regime scale: VR<1 -> mean-reverting -> full size
        scale = min(1.0, max(0.2, 1.3 - self.vr))

        # --- state machine ---
        if step >= self.warmup:
            if self.state == 0:
                if step >= self.cooldown_until and abs(z) > self.entry_z and abs(z) < self.stop_z and self.vr < 1.15:
                    self.state = -1 if z > 0 else 1
                    self.entry_step = step
            else:
                held = step - self.entry_step
                adverse = (self.state == -1 and z > self.stop_z) or (self.state == 1 and z < -self.stop_z)
                reverted = (self.state == -1 and z < -0.1) or (self.state == 1 and z > 0.1)
                trending = self.vr > 1.5 and held >= self.min_hold
                if adverse or held >= self.max_hold or (held >= self.min_hold and (reverted or trending)):
                    self.state = 0
                    self.cooldown_until = step + 60

        # desired base position
        if self.state != 0:
            conv = min(1.0, max(0.35, abs(z) / 3.0))
            desired = self.state * self.max_pos * 0.9 * conv * scale
            if abs(desired) < 25:
                desired = self.state * 25.0
        else:
            desired = 0.0

        # move base target slowly toward desired (small steps)
        gap = desired - self.base_tgt
        stepc = 2.0
        if abs(gap) <= stepc:
            self.base_tgt = desired
        else:
            self.base_tgt += stepc if gap > 0 else -stepc

        # dither to stay active
        d = 2.5 * math.sin(2 * math.pi * step / 11.0 + self.phase)
        target = int(round(self.base_tgt + d))
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        orders = []
        if diff != 0:
            qty = min(abs(diff), 3, self.max_qty)
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(qty)})
        return orders
