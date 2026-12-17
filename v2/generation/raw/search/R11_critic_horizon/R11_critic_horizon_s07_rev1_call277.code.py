# Strategy: Slow order-book depth-asymmetry follower that takes 300-1500 step directional positions when the long-run smoothed resting-depth skew (bids vs asks over 5 levels, normalised against its own session baseline) persists, and resizes in small steps using live book-skew surprises and short-term price stretch, with minimum-hold, signal-reversal, trailing, hard-stop and time-stop exits.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # depth-skew filters (slow regime signal)
        self.a_fast = 1.0 / 60.0
        self.a_slow = 1.0 / 400.0
        self.a_base = 1.0 / 2500.0
        self.a_var = 1.0 / 1500.0
        self.ema_fast = None
        self.ema_slow = None
        self.ema_base = None
        self.dev_var = None

        # tactical components (market-driven small resizing)
        self.a_di_var = 1.0 / 200.0
        self.di_var = None
        self.a_px = 1.0 / 25.0
        self.px_ema = None
        self.tac_amp = 5.0

        # volatility
        self.a_vol = 1.0 / 500.0
        self.ret_var = None
        self.last_mid = None

        self.n = 0
        self.warmup = 150

        # position state (durations counted in observed ticks)
        self.d = 0
        self.entry_n = 0
        self.entry_price = 0.0
        self.best_pnl = 0.0
        self.cooldown_until = 0

        self.min_hold = 300
        self.max_hold = 1500
        self.entry_thr = 0.8
        self.reverse_thr = 0.3
        self.step_size = 3

    def _depth_imbalance(self, bids, asks):
        w = (1.0, 0.8, 0.6, 0.45, 0.35)
        b = 0.0
        a = 0.0
        for i, lvl in enumerate(bids[:5]):
            try:
                b += w[i] * float(lvl[1])
            except Exception:
                pass
        for i, lvl in enumerate(asks[:5]):
            try:
                a += w[i] * float(lvl[1])
            except Exception:
                pass
        tot = a + b
        if tot <= 0:
            return 0.0
        return (b - a) / tot

    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        mid = obs.get("mid", None)
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []
        pos = int(obs.get("position", 0))

        if mid is None or not np.isfinite(mid) or mid <= 0:
            bb = obs.get("best_bid", None)
            ba = obs.get("best_ask", None)
            if bb and ba and np.isfinite(bb) and np.isfinite(ba):
                mid = 0.5 * (bb + ba)
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        mid = float(mid)

        # ---- volatility ----
        if self.last_mid is not None and self.last_mid > 0:
            r = mid - self.last_mid
            if self.ret_var is None:
                self.ret_var = max(r * r, self.tick ** 2)
            else:
                self.ret_var += self.a_vol * (r * r - self.ret_var)
        self.last_mid = mid
        sigma = math.sqrt(self.ret_var) if self.ret_var else self.tick
        sigma = max(sigma, 0.25 * self.tick)

        # ---- depth-skew signal ----
        di = self._depth_imbalance(bids, asks)
        self.n += 1
        n = self.n
        if self.ema_fast is None:
            self.ema_fast = di
            self.ema_slow = di
            self.ema_base = di
            self.dev_var = 0.01
            self.di_var = 0.02
            self.px_ema = mid
        else:
            self.ema_fast += self.a_fast * (di - self.ema_fast)
            self.ema_slow += self.a_slow * (self.ema_fast - self.ema_slow)
            self.ema_base += self.a_base * (di - self.ema_base)
            self.px_ema += self.a_px * (mid - self.px_ema)
        dev = self.ema_slow - self.ema_base
        self.dev_var += self.a_var * (dev * dev - self.dev_var)
        s = dev / math.sqrt(self.dev_var + 1e-9) if n > self.warmup else 0.0
        s = max(-4.0, min(4.0, s))

        # ---- tactical (fast, market-driven) inputs ----
        surprise = di - self.ema_fast
        self.di_var += self.a_di_var * (surprise * surprise - self.di_var)
        z_di = surprise / math.sqrt(self.di_var + 1e-9)
        z_di = max(-2.5, min(2.5, z_di))
        z_px = (mid - self.px_ema) / (sigma * 5.0)
        z_px = max(-2.5, min(2.5, z_px))

        # ---- state machine ----
        trail = 4.0 * sigma * math.sqrt(300.0)
        hard = 1.5 * trail
        if self.d == 0:
            if n > self.warmup and n >= self.cooldown_until and abs(s) > self.entry_thr:
                self.d = 1 if s > 0 else -1
                self.entry_n = n
                self.entry_price = mid
                self.best_pnl = 0.0
        else:
            held = n - self.entry_n
            pnl = self.d * (mid - self.entry_price)
            if pnl > self.best_pnl:
                self.best_pnl = pnl
            exit_now = False
            if pnl < -hard:
                exit_now = True
            elif held >= self.max_hold:
                exit_now = True
            elif held >= self.min_hold:
                if self.d * s < -self.reverse_thr:
                    exit_now = True
                elif self.best_pnl - pnl > trail and self.best_pnl > 0.5 * trail:
                    exit_now = True
            if exit_now:
                self.d = 0
                self.cooldown_until = n + 30

        # ---- target sizing ----
        if self.d != 0:
            held = n - self.entry_n
            support = self.d * s
            conv = max(0.0, min(1.0, support / 2.0))
            size = 15.0 + 55.0 * conv
            ramp = min(1.0, (held + 1) / 60.0)
            base_target = self.d * size * ramp
        else:
            base_target = 0.0

        # Tactical overlay: lean with fresh depth surprises, lean against
        # short-term price stretch (buy cheaper / sell richer around the core).
        tac = 0.6 * z_di - 0.4 * z_px
        tactical = int(round(self.tac_amp * max(-1.0, min(1.0, tac / 1.5))))

        target = int(round(base_target)) + tactical
        target = max(-self.max_pos, min(self.max_pos, target))

        gap = target - pos
        if gap == 0:
            return []
        qty = min(abs(gap), self.step_size, self.max_qty)
        if qty <= 0:
            return []
        side = "buy" if gap > 0 else "sell"
        return [{"side": side, "type": "market", "qty": int(qty)}]
