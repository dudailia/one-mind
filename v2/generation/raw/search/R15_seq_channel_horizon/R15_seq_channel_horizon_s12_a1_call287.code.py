# Strategy: Equity-curve regime trader that runs 300-1500 step long/short episodes, sizing each episode by its own mark-to-market equity-curve efficiency and drawdown from the episode high-water mark. It ends an episode when that drawdown or an equity roll-over appears, then continues in the same direction after a profitable episode or reverses after a losing one, adjusting size 1-3 shares at a time.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_mid = None
        self.prev_pos = 0
        self.first_mid = None
        self.warm = 0

        # per-share mid move variance (risk unit), MTM P&L EMAs
        self.var = None
        self.ema_fast = 0.0
        self.ema_slow = 0.0

        # episode state
        self.phase = "idle"
        self.ep_dir = 1
        self.E0 = 0.0
        self.Epk = 0.0
        self.ep_len = 0
        self.ep_path = 0.0
        self.last_pnl = 0.0
        self.since_trade = 0

    def _start_episode(self, E, direction):
        self.ep_dir = direction
        self.E0 = E
        self.Epk = E
        self.ep_len = 0
        self.ep_path = 0.0
        self.ema_slow = 0.0
        self.phase = "run"

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        if not (mid > 0) or not math.isfinite(mid):
            return []
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        E = cash + pos * mid

        if self.first_mid is None:
            self.first_mid = mid

        # mark-to-market P&L from inventory held over the last step
        dmark = 0.0
        if self.prev_mid is not None:
            r = mid - self.prev_mid
            dmark = self.prev_pos * r
            if self.var is None:
                self.var = max(r * r, (self.tick * 0.5) ** 2)
            else:
                self.var = 0.98 * self.var + 0.02 * r * r
            self.ema_fast = 0.85 * self.ema_fast + 0.15 * dmark
            self.ema_slow = 0.99 * self.ema_slow + 0.01 * dmark
            self.ep_path += abs(dmark)
        self.prev_mid = mid

        sig = math.sqrt(self.var) if self.var else self.tick
        sig = max(sig, self.tick * 0.25)

        target = 0
        if self.phase == "idle":
            self.warm += 1
            if self.warm >= 10:
                d = 1 if mid >= self.first_mid else -1
                self._start_episode(E, d)

        if self.phase == "run":
            self.ep_len += 1
            if E > self.Epk:
                self.Epk = E
            epnl = E - self.E0
            dd = self.Epk - E
            U = max(abs(pos), 15) * sig * math.sqrt(200.0)

            end = False
            if self.ep_len >= 1500:
                end = True
            elif dd > 6.0 * U and self.ep_len >= 50:
                end = True  # catastrophic risk stop
            elif self.ep_len >= 300:
                if dd > 2.5 * U:
                    end = True
                elif epnl > 1.5 * U and self.ema_slow < 0 and dd > 0.8 * U:
                    end = True  # equity curve rolling over after a gain

            if end:
                self.last_pnl = epnl
                self.phase = "exit"
            else:
                eff = epnl / (self.ep_path + 1e-9) if self.ep_path > 0 else 0.0
                eff = max(-1.0, min(1.0, eff))
                if eff >= 0:
                    base = 25.0 + 70.0 * eff
                else:
                    base = 25.0 * (1.0 + 0.6 * eff)
                throttle = max(0.35, 1.0 - dd / (3.0 * U + 1e-9))
                base *= throttle
                # lean in when recent MTM P&L is positive, ease off when negative
                lean = 3 if self.ema_fast > 0 else -3
                size = int(round(base)) + lean
                size = max(5, min(self.max_pos, size))
                # cash-based risk control: shrink if equity has fallen sharply
                if E < self.E0 - 8.0 * U:
                    size = max(5, size // 2)
                target = self.ep_dir * size

        if self.phase == "exit":
            target = 0
            if pos == 0:
                nd = self.ep_dir if self.last_pnl > 0 else -self.ep_dir
                self._start_episode(E, nd)
                target = nd * 3

        diff = target - pos
        step_cap = 4 if self.phase == "exit" else 3
        if diff != 0:
            qty = min(abs(diff), step_cap)
            side = "buy" if diff > 0 else "sell"
        elif self.since_trade >= 2 and self.phase == "run":
            # small breathing adjustment driven by recent MTM P&L sign
            push = self.ep_dir if self.ema_fast > 0 else -self.ep_dir
            side = "buy" if push > 0 else "sell"
            qty = 1
        else:
            qty = 0
            side = "buy"

        if side == "buy":
            qty = min(qty, self.max_pos - pos)
        else:
            qty = min(qty, self.max_pos + pos)
        qty = int(max(0, min(qty, self.max_qty)))

        self.prev_pos = pos
        if qty <= 0:
            self.since_trade += 1
            return []

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        if side == "buy":
            px = float(asks[0][0]) if asks else float(obs.get("best_ask", mid + self.tick))
            if not (px > 0):
                px = mid + self.tick
        else:
            px = float(bids[0][0]) if bids else float(obs.get("best_bid", mid - self.tick))
            if not (px > 0):
                px = mid - self.tick
        px = round(round(px / self.tick) * self.tick, 2)

        self.since_trade = 0
        return [{"side": side, "type": "limit", "price": px, "qty": qty}]
