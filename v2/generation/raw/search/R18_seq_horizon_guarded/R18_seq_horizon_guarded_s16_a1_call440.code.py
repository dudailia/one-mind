# Strategy: Meta-order detector that rides the direction of persistent, long-memory trade-sign imbalance (counted trades over a ~400-step half-life, gated by multi-lag sign autocorrelation and damped once price impact looks exhausted), holding 300-1500 steps and adjusting size in small market-order steps with a short-range dip/rally execution overlay.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_trades = None

        # Trade-count sign accumulators (per-step decay, ~400-step half-life)
        self.decay = 0.5 ** (1.0 / 400.0)
        self.Sb = 0.0
        self.Ss = 0.0

        # Sign persistence (long memory) estimates, per-trade EWMA
        self.sign_hist = []
        self.lags = (1, 5, 10)
        self.rho = {k: 0.0 for k in self.lags}
        self.ms = 0.0
        self.rho_alpha = 0.003
        self.n_trades_seen = 0

        # Volatility and slow price anchor
        self.last_mid = None
        self.var = None
        self.ema_slow = None
        self.ema_slow_a = 1.0 - 0.5 ** (1.0 / 400.0)

        # Smoothed conviction
        self.core = 0.0
        self.core_a = 1.0 / 150.0

        # Position state machine
        self.dir = 0
        self.hold = 0
        self.cooldown = 0
        self.best_px = None
        self.n_steps = 0

        self.mids = []

    # ---------- helpers ----------
    def _new_trades(self, tp, tv):
        cur = list(zip(tp, tv))
        prev = self.prev_trades
        self.prev_trades = cur
        if prev is None:
            return cur
        L = len(prev)
        found = L
        for s in range(L + 1):
            seg = prev[s:]
            n = len(seg)
            if n <= len(cur) and cur[:n] == seg:
                found = s
                break
        return cur[L - found:]

    def _update_persistence(self, s):
        a = self.rho_alpha
        h = self.sign_hist
        for k in self.lags:
            if len(h) >= k:
                self.rho[k] += a * (s * h[-k] - self.rho[k])
        self.ms += a * (s - self.ms)
        h.append(s)
        if len(h) > 20:
            del h[0]
        self.n_trades_seen += 1

    def _persistence(self):
        base = self.ms * self.ms
        denom = max(1e-6, 1.0 - base)
        vals = [(self.rho[k] - base) / denom for k in self.lags]
        # weight longer lags more: long memory is the meta-order signature
        return 0.2 * vals[0] + 0.35 * vals[1] + 0.45 * vals[2]

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        self.n_steps += 1
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")
        if mid is None or not (mid > 0):
            if bb and ba and bb > 0 and ba > 0:
                mid = 0.5 * (bb + ba)
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        mid = float(mid)
        pos = int(obs.get("position", 0))

        # --- volatility & slow anchor ---
        if self.last_mid is not None:
            r = mid - self.last_mid
            if self.var is None:
                self.var = max(r * r, (self.tick * 0.5) ** 2)
            else:
                self.var += 0.01 * (r * r - self.var)
        self.last_mid = mid
        sigma = math.sqrt(self.var) if self.var else self.tick
        sigma = max(sigma, self.tick * 0.2)
        if self.ema_slow is None:
            self.ema_slow = mid
        else:
            self.ema_slow += self.ema_slow_a * (mid - self.ema_slow)

        self.mids.append(mid)
        if len(self.mids) > 30:
            del self.mids[0]

        # --- trades ---
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        n = min(len(tp), len(tv))
        new = self._new_trades(list(tp[-n:]) if n else [], list(tv[-n:]) if n else [])
        nb = 0
        ns = 0
        for _, v in new:
            if v > 0:
                nb += 1
                self._update_persistence(1.0)
            elif v < 0:
                ns += 1
                self._update_persistence(-1.0)
        self.Sb = self.decay * self.Sb + nb
        self.Ss = self.decay * self.Ss + ns
        neff = self.Sb + self.Ss

        # --- raw meta-order conviction ---
        raw = 0.0
        if neff >= 30 and self.n_trades_seen >= 60:
            imb = (self.Sb - self.Ss) / neff
            P = self._persistence()
            gate = min(1.5, max(0.0, (P + 0.02) / 0.10))
            raw = math.tanh(imb / 0.15) * gate
            # impact-exhaustion damping: if price already ran far with the flow,
            # the hidden order is largely priced in
            drift = (mid - self.ema_slow) / (sigma * math.sqrt(400.0))
            if raw != 0.0 and drift * raw > 0:
                ex = abs(drift)
                if ex > 1.5:
                    raw *= max(0.2, 1.0 - 0.4 * (ex - 1.5))
            elif raw != 0.0 and drift * raw < 0:
                # flow being absorbed against price: modestly more conviction
                raw *= min(1.3, 1.0 + 0.1 * abs(drift))
            raw = max(-1.5, min(1.5, raw))
        self.core += self.core_a * (raw - self.core)
        core = self.core

        # --- position state machine ---
        if self.cooldown > 0:
            self.cooldown -= 1
        if self.dir == 0:
            if self.cooldown == 0 and abs(core) > 0.30:
                self.dir = 1 if core > 0 else -1
                self.hold = 0
                self.best_px = mid
        else:
            self.hold += 1
            if self.dir > 0:
                self.best_px = max(self.best_px, mid)
                adverse = self.best_px - mid
            else:
                self.best_px = min(self.best_px, mid)
                adverse = mid - self.best_px
            stop_dist = 6.0 * sigma * math.sqrt(600.0)
            aligned = core * self.dir
            exit_now = False
            long_cool = False
            if adverse > stop_dist:
                exit_now, long_cool = True, True
            elif aligned < -0.25:
                exit_now = True
            elif self.hold >= 300 and aligned < 0.08:
                exit_now = True
            elif self.hold > 1500:
                exit_now, long_cool = True, True
            if exit_now:
                self.dir = 0
                self.hold = 0
                self.best_px = None
                self.cooldown = 200 if long_cool else 60

        if self.dir != 0:
            mag = abs(core)
            size = 30.0 + 70.0 * (mag - 0.30) / 0.50
            size = max(30.0, min(90.0, size))
            core_target = self.dir * size
        else:
            core_target = 0.0

        # --- execution overlay: accumulate on short dips, trim on short rallies ---
        overlay = 0.0
        if len(self.mids) >= 10:
            window = self.mids[-20:]
            hi = max(window)
            lo = min(window)
            if hi - lo > 1e-9:
                rpos = (mid - lo) / (hi - lo)
                wob = (0.5 - rpos) * 2.0
                amp = 3.0 + 0.10 * abs(core_target)
                overlay = wob * amp

        target = int(round(core_target + overlay))
        target = max(-self.max_pos, min(self.max_pos, target))

        diff = target - pos
        orders = []
        if diff != 0:
            qty = min(2, abs(diff), self.max_qty)
            if qty > 0:
                orders.append({"side": "buy" if diff > 0 else "sell",
                               "type": "market", "qty": int(qty)})
        return orders
