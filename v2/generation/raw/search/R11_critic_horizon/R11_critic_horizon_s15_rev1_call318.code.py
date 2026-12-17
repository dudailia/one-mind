# Strategy: Liquidity-stress residual trader that builds a composite market-stress index (fast/slow realized-vol ratio, spread widening, total-depth thinning), strips out the part explained by the recent ~400-step price move, and holds 300-1500 step positions against unexplained stress (short when stress builds, long when it eases) with hysteresis, minimum hold, stop and time-stop exits, resizing in small steps with a market-driven micro-rebalance around target.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.buf_len = 400
        self.lm_buf = np.zeros(self.buf_len)
        self.count = 0
        self.prev_lm = None
        self.prev_trade_sig = None

        self.a_fast = 2.0 / (100 + 1)
        self.a_slow = 2.0 / (800 + 1)
        self.a_mom = 2.0 / (3000 + 1)
        self.a_sig = 2.0 / (150 + 1)

        self.fv = None
        self.sv = None
        self.fs = None
        self.ss = None
        self.fd = None
        self.sd = None

        self.mean_s = 0.0
        self.mean_m = 0.0
        self.cov_sm = 0.0
        self.var_m = 0.0
        self.var_r = 0.0
        self.zs = 0.0

        self.pos_dir = 0
        self.held = 0
        self.entry_lm = 0.0
        self.cooldown = 0
        self.tgt_level = 0.0
        self.warmup = 300
        self.last_dither = 1

    def _ema(self, old, x, a):
        if old is None:
            return x
        return old + a * (x - old)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _micro_dither(self, r, obs):
        # Market-driven micro-rebalance: lean against the last tick move;
        # if the mid did not move, lean with top-of-book queue imbalance;
        # if that is balanced, use the sign of the latest new trade.
        d = 0
        if r > 1e-12:
            d = -1
        elif r < -1e-12:
            d = 1
        else:
            bids = obs.get("bids") or []
            asks = obs.get("asks") or []
            bq = float(bids[0][1]) if bids else 0.0
            aq = float(asks[0][1]) if asks else 0.0
            tot = bq + aq
            if tot > 0:
                imb = (bq - aq) / tot
                if imb > 0.1:
                    d = 1
                elif imb < -0.1:
                    d = -1
            if d == 0:
                tv = obs.get("trade_volumes") or []
                tp = obs.get("trade_prices") or []
                sig = (len(tv), float(tv[-1]) if tv else 0.0,
                       float(tp[-1]) if tp else 0.0)
                if tv and sig != self.prev_trade_sig:
                    d = -1 if tv[-1] > 0 else 1
                self.prev_trade_sig = sig
        if d == 0:
            d = -self.last_dither
        self.last_dither = d
        return d

    def _tick(self, obs):
        pos = int(obs.get("position", 0))
        mid = obs.get("mid", None)
        bb = obs.get("best_bid", None)
        ba = obs.get("best_ask", None)
        if mid is None or not (mid == mid) or mid <= 0:
            if bb and ba and bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            else:
                return []
        mid = float(mid)
        lm = math.log(mid)

        # --- feature updates ---
        r = 0.0 if self.prev_lm is None else lm - self.prev_lm
        self.prev_lm = lm
        r2 = r * r
        self.fv = self._ema(self.fv, r2, self.a_fast)
        self.sv = self._ema(self.sv, r2, self.a_slow)

        spr = obs.get("spread", None)
        if spr is None or not (spr == spr) or spr <= 0:
            spr = self.tick
        ls = math.log(max(float(spr), self.tick * 0.5) / mid)
        self.fs = self._ema(self.fs, ls, self.a_fast)
        self.ss = self._ema(self.ss, ls, self.a_slow)

        depth = 0.0
        for lvl in (obs.get("bids") or []):
            depth += float(lvl[1])
        for lvl in (obs.get("asks") or []):
            depth += float(lvl[1])
        ld = math.log(depth + 1.0)
        self.fd = self._ema(self.fd, ld, self.a_fast)
        self.sd = self._ema(self.sd, ld, self.a_slow)

        eps = 1e-12
        stress = (0.5 * math.log((self.fv + eps) / (self.sv + eps))
                  + (self.fs - self.ss) - (self.fd - self.sd))

        # price move over ~400 observations, vol-normalised
        idx = self.count % self.buf_len
        if self.count >= self.buf_len:
            old_lm = self.lm_buf[idx]
            horizon = self.buf_len
        elif self.count > 0:
            old_lm = self.lm_buf[0]
            horizon = self.count
        else:
            old_lm = lm
            horizon = 1
        self.lm_buf[idx] = lm
        self.count += 1
        sig = math.sqrt(max(self.sv, 1e-12))
        m = (lm - old_lm) / (sig * math.sqrt(horizon) + 1e-9)
        m = max(-6.0, min(6.0, m))

        # running regression of stress on the price move -> residual stress
        a = max(self.a_mom, 1.0 / self.count)
        self.mean_s += a * (stress - self.mean_s)
        self.mean_m += a * (m - self.mean_m)
        ds = stress - self.mean_s
        dm = m - self.mean_m
        self.cov_sm += a * (ds * dm - self.cov_sm)
        self.var_m += a * (dm * dm - self.var_m)
        beta = self.cov_sm / self.var_m if self.var_m > 1e-6 else 0.0
        beta = max(-2.0, min(2.0, beta))
        resid = ds - beta * dm
        self.var_r += a * (resid * resid - self.var_r)
        z = resid / math.sqrt(self.var_r + 1e-9)
        z = max(-4.0, min(4.0, z))
        self.zs += self.a_sig * (z - self.zs)
        signal = -self.zs  # unexplained stress -> short, easing -> long

        # --- position state machine ---
        if self.cooldown > 0:
            self.cooldown -= 1
        if self.count >= self.warmup:
            if self.pos_dir != 0:
                self.held += 1
                pnl_units = self.pos_dir * (lm - self.entry_lm) / (sig * math.sqrt(400.0) + 1e-9)
                exit_now = False
                if self.held >= 1500:
                    exit_now = True
                elif pnl_units < -2.5:
                    exit_now = True
                elif self.held >= 300 and self.pos_dir * signal < -0.1:
                    exit_now = True
                if exit_now:
                    self.pos_dir = 0
                    self.held = 0
                    self.cooldown = 150
            if self.pos_dir == 0 and self.cooldown == 0:
                if signal > 0.8:
                    self.pos_dir = 1
                elif signal < -0.8:
                    self.pos_dir = -1
                if self.pos_dir != 0:
                    self.held = 0
                    self.entry_lm = lm

        # target sizing
        if self.pos_dir != 0:
            mag = 25.0 + 40.0 * (abs(signal) - 0.5)
            mag = max(15.0, min(80.0, mag))
            volf = math.sqrt((self.sv + eps) / (self.fv + eps))
            volf = max(0.6, min(1.3, volf))
            desired = self.pos_dir * mag * volf
        else:
            desired = 0.0

        # move target level in small steps
        step_sz = 2.0
        diff = desired - self.tgt_level
        if diff > step_sz:
            diff = step_sz
        elif diff < -step_sz:
            diff = -step_sz
        self.tgt_level += diff

        # market-driven micro-rebalance around the target
        dither = self._micro_dither(r, obs)
        eff = int(round(self.tgt_level)) + dither
        eff = max(-self.max_pos, min(self.max_pos, eff))

        delta = eff - pos
        if delta == 0:
            return []
        qty = min(abs(delta), self.max_qty)
        side = "buy" if delta > 0 else "sell"
        return [{"side": side, "type": "market", "qty": int(qty)}]
