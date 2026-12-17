# Strategy: Conditions the slow (~100/600-step EMA) mid-price trend on UNSIGNED trade-activity regime (new-trade volume intensity, ~150-step vs ~1000-step rate) — it FOLLOWS trends that unfold on expanding activity and FADES trends that unfold on contracting activity, holding each view for roughly 300-1500 steps and nudging size in 1-3 share steps as short-term activity ebbs and flows.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # price EMAs
        self.ema_f = None
        self.ema_s = None
        self.a_f = 2.0 / (100 + 1)
        self.a_s = 2.0 / (600 + 1)
        # volatility of 1-step mid changes
        self.var = None
        self.a_v = 2.0 / (300 + 1)
        self.prev_mid = None

        # unsigned activity rates
        self.vol_vf = None   # ~20 steps
        self.vol_f = None    # ~150 steps
        self.vol_s = None    # ~1000 steps
        self.a_vf = 2.0 / (20 + 1)
        self.a_volf = 2.0 / (150 + 1)
        self.a_vols = 2.0 / (1000 + 1)

        self.prev_trades = []
        self.target_s = 0.0
        self.a_t = 2.0 / (60 + 1)
        self.n = 0

    def _new_volume(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        self.prev_trades = cur
        if not cur:
            return 0.0
        if not prev:
            return 0.0
        lp = len(prev)
        new = cur
        for s in range(0, lp + 1):
            k = lp - s
            if k > len(cur):
                continue
            if prev[s:] == cur[:k]:
                new = cur[k:]
                break
        return float(sum(abs(v) for _, v in new))

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        if mid <= 0 or bb is None or ba is None or bb <= 0 or ba <= 0:
            return []
        self.n += 1

        newv = self._new_volume(list(obs.get("trade_prices", []) or []),
                                list(obs.get("trade_volumes", []) or []))

        # --- price state ---
        if self.ema_f is None:
            self.ema_f = mid
            self.ema_s = mid
            self.prev_mid = mid
            self.var = (max(self.tick, 0.0005 * mid)) ** 2
        d = mid - self.prev_mid
        self.prev_mid = mid
        self.var += self.a_v * (d * d - self.var)
        self.ema_f += self.a_f * (mid - self.ema_f)
        self.ema_s += self.a_s * (mid - self.ema_s)

        # --- activity state ---
        if self.vol_s is None:
            self.vol_vf = newv
            self.vol_f = newv
            self.vol_s = newv
        else:
            self.vol_vf += self.a_vf * (newv - self.vol_vf)
            self.vol_f += self.a_volf * (newv - self.vol_f)
            self.vol_s += self.a_vols * (newv - self.vol_s)

        if self.n < 40:
            return []

        sigma = math.sqrt(max(self.var, 1e-12))
        sigma = max(sigma, 0.25 * self.tick)
        # slow trend, normalized by expected diffusion over ~300 steps
        z = (self.ema_f - self.ema_s) / (sigma * math.sqrt(300.0))
        trend = math.tanh(1.5 * z)

        eps = 1e-6 + 0.01 * max(self.vol_s, 0.0)
        act = math.log((self.vol_f + eps) / (self.vol_s + eps))
        act = max(-2.0, min(2.0, act))
        regime = math.tanh(3.0 * act)  # +: expanding -> follow, -: contracting -> fade

        short_act = math.log((self.vol_vf + eps) / (self.vol_f + eps))
        short_act = max(-2.0, min(2.0, short_act))
        modulate = 1.0 + 0.3 * math.tanh(short_act)

        # warm-up confidence ramp
        conf = min(1.0, self.n / 400.0)
        core = self.max_pos * trend * regime * conf
        raw_target = core * modulate
        raw_target = max(-self.max_pos, min(self.max_pos, raw_target))

        # light smoothing of target so position moves in small steps
        self.target_s += self.a_t * (raw_target - self.target_s)
        target = int(round(self.target_s))
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        if diff == 0:
            return []
        step_qty = min(abs(diff), 3, self.max_qty)
        if step_qty <= 0:
            return []
        if diff > 0:
            return [{"side": "buy", "type": "limit", "price": round(float(ba), 2), "qty": int(step_qty)}]
        else:
            return [{"side": "sell", "type": "limit", "price": round(float(bb), 2), "qty": int(step_qty)}]
