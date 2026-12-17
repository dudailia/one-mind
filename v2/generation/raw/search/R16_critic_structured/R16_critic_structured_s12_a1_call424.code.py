# Strategy: Reads tape trading intensity (volume of newly arriving prints per step versus its own slow norm) to decide how to treat the ~20-step volatility-normalized mid move, following that move when the tape is busier than usual and fading it when the tape is quiet, and resizes smoothly toward the target over roughly 15-40 steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_prices = []
        self.prev_vols = []
        self.mids = []
        self.lookback = 20

        self.act_fast = None
        self.act_slow = None
        self.cnt_fast = None
        self.cnt_slow = None
        self.var_ema = None
        self.last_mid = None
        self.smooth_target = 0.0
        self.n = 0

    def _new_prints(self, prices, vols):
        """Return list of signed volumes of prints that are new since last step."""
        pp, pv = self.prev_prices, self.prev_vols
        L = len(pp)
        if L == 0:
            return list(vols)
        cur_n = len(prices)
        for s in range(L + 1):
            k = L - s
            if k > cur_n:
                continue
            if k == 0:
                return list(vols)
            if pp[s:] == prices[:k] and pv[s:] == vols[:k]:
                return list(vols[k:])
        return list(vols)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if mid is None or not np.isfinite(mid) or mid <= 0:
            return []
        prices = [float(p) for p in (obs.get("trade_prices") or [])]
        vols = [float(v) for v in (obs.get("trade_volumes") or [])]
        m = min(len(prices), len(vols))
        prices, vols = prices[-m:] if m else [], vols[-m:] if m else []

        new = self._new_prints(prices, vols)
        self.prev_prices, self.prev_vols = prices, vols
        act = sum(abs(v) for v in new)
        cnt = float(len(new))

        # activity EMAs
        af, aslow = 2.0 / (8 + 1), 2.0 / (200 + 1)
        if self.act_fast is None:
            self.act_fast = act
            self.act_slow = max(act, 1e-6)
            self.cnt_fast = cnt
            self.cnt_slow = max(cnt, 1e-6)
        else:
            self.act_fast += af * (act - self.act_fast)
            self.act_slow += aslow * (act - self.act_slow)
            self.cnt_fast += af * (cnt - self.cnt_fast)
            self.cnt_slow += aslow * (cnt - self.cnt_slow)

        # volatility of mid changes
        if self.last_mid is not None:
            d = mid - self.last_mid
            if self.var_ema is None:
                self.var_ema = max(d * d, (self.tick ** 2))
            else:
                self.var_ema += (2.0 / 101) * (d * d - self.var_ema)
        self.last_mid = mid
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]
        self.n += 1

        pos = int(obs.get("position", 0))
        if len(self.mids) <= self.lookback or self.var_ema is None:
            return []

        sd = math.sqrt(max(self.var_ema, (0.25 * self.tick) ** 2))
        move = mid - self.mids[-1 - self.lookback]
        move_z = move / (sd * math.sqrt(self.lookback))
        move_z = max(-3.0, min(3.0, move_z))

        # intensity regime: blend of volume intensity and print-count intensity
        r_vol = math.log((self.act_fast + 1e-3) / (self.act_slow + 1e-3))
        r_cnt = math.log((self.cnt_fast + 1e-3) / (self.cnt_slow + 1e-3))
        regime = 0.6 * r_vol + 0.4 * r_cnt
        warm = min(1.0, self.n / 60.0)
        w = math.tanh(2.0 * regime) * warm
        # quiet tape -> fade (w<0), busy tape -> follow (w>0)

        raw = w * math.tanh(0.8 * move_z) * 1.6
        raw = max(-1.0, min(1.0, raw))
        target = raw * self.max_pos

        self.smooth_target += 0.12 * (target - self.smooth_target)
        tgt = int(round(max(-self.max_pos, min(self.max_pos, self.smooth_target))))
        diff = tgt - pos
        if diff == 0:
            return []

        orders = []
        side = "buy" if diff > 0 else "sell"
        remaining = abs(diff)
        small = remaining <= 3 and bb is not None and ba is not None and ba > bb
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            if small:
                # small adjustments: marketable limit at the touch
                px = ba if side == "buy" else bb
                orders.append({"side": side, "type": "limit",
                               "price": round(float(px), 2), "qty": int(q)})
            else:
                orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
            if len(orders) >= 3:
                break
        return orders
