# Strategy: An insider-chasing momentum speculator that jumps into sharp price moves with market orders, pyramids or trims as the move continues or stalls, grabs profits fast on mark-to-market gains, dumps on large losses, and sizes each bet by how the session's cash-plus-holdings equity is going.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.state = "flat"
        self.d = 0
        self.target = 0
        self.entry_step = 0
        self.entry_equity = 0.0
        self.peak_pnl = 0.0
        self.fast_exit = False
        self.prev_pos = 0
        self.last_change = 0
        self.start_equity = None

    # ---------- helpers ----------
    def _market(self, delta, pos):
        if delta > 0:
            delta = min(delta, self.max_pos - pos)
        else:
            delta = max(delta, -self.max_pos - pos)
        if delta == 0:
            return []
        side = "buy" if delta > 0 else "sell"
        n = abs(int(delta))
        out = []
        while n > 0 and len(out) < self.max_orders:
            q = min(n, self.max_qty)
            out.append({"side": side, "type": "market", "qty": int(q)})
            n -= q
        return out

    def _start_trade(self, d, target, step, equity):
        self.state = "build"
        self.d = d
        self.target = max(5, min(self.max_pos, int(target)))
        self.entry_step = step
        self.entry_equity = equity
        self.peak_pnl = 0.0
        self.fast_exit = False

    def _sign(self, x):
        return 1 if x > 0 else (-1 if x < 0 else 0)

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        step = int(obs.get("step", 0))
        mid = obs.get("mid")
        tp = obs.get("trade_prices") or []
        if mid is None or not np.isfinite(mid) or mid <= 0:
            if len(tp) > 0:
                mid = float(tp[-1])
            elif self.mids:
                mid = self.mids[-1]
            else:
                return []
        mid = float(mid)
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]

        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        equity = cash + pos * mid
        if self.start_equity is None:
            self.start_equity = equity
        if pos != self.prev_pos:
            self.last_change = step
        self.prev_pos = pos

        spread = obs.get("spread")
        try:
            spread = float(spread)
            if not np.isfinite(spread) or spread < 0:
                spread = self.tick
        except Exception:
            spread = self.tick

        # volatility of mids
        arr = np.array(self.mids[-61:], dtype=float)
        if len(arr) >= 5:
            sigma = float(np.std(np.diff(arr)))
        else:
            sigma = 0.0
        sigma = max(sigma, self.tick, spread * 0.5, mid * 1e-4)

        # sharp-move signal: 5-step move vs. vol
        if len(self.mids) >= 6:
            move5 = self.mids[-1] - self.mids[-6]
            z = move5 / (sigma * math.sqrt(5.0))
        else:
            z = 0.0
        move3 = self.mids[-1] - self.mids[-4] if len(self.mids) >= 4 else 0.0

        tv = obs.get("trade_volumes") or []
        tv = list(tv)[-15:]
        tot = sum(abs(v) for v in tv)
        imb = (sum(tv) / tot) if tot > 0 else 0.0

        strong_dir = 0
        if abs(z) >= 2.0:
            strong_dir = self._sign(z)
        elif abs(z) >= 1.3 and abs(imb) >= 0.4 and self._sign(imb) == self._sign(z):
            strong_dir = self._sign(z)

        # equity-driven sizing: shrink bets when the session is bleeding
        session_pnl = equity - self.start_equity
        risk_unit = max(self.max_pos * mid * 0.10, 1e-9)
        mult = min(1.0, max(0.3, 1.0 + session_pnl / risk_unit))
        full_target = int(round(self.max_pos * mult))

        orders = []

        # ---------- FLAT ----------
        if self.state == "flat":
            if pos != 0:
                self.state = "exit"
                self.fast_exit = False
            else:
                idle = step - self.last_change
                if strong_dir != 0:
                    self._start_trade(strong_dir, full_target, step, equity)
                elif idle >= 3 and len(self.mids) >= 10:
                    d = self._sign(imb)
                    if d == 0:
                        d = self._sign(self.mids[-1] - self.mids[-10])
                    if d == 0:
                        d = 1 if np.random.rand() < 0.5 else -1
                    self._start_trade(d, max(10, full_target * 0.3), step, equity)
                else:
                    return []

        # ---------- IN TRADE (build / hold) ----------
        if self.state in ("build", "hold"):
            trade_pnl = equity - self.entry_equity
            self.peak_pnl = max(self.peak_pnl, trade_pnl)
            scale = max(abs(pos), 10) * sigma
            age = step - self.entry_step

            if trade_pnl < -6.0 * scale and age >= 2:
                # someone knew the other way - dump everything
                self.state = "exit"
                self.fast_exit = True
            elif strong_dir == -self.d and abs(z) >= 2.5 and age >= 3:
                # flip: the insiders changed sides
                self._start_trade(strong_dir, full_target, step, equity)
                want = self.d * min(self.target, 20)
                return self._market(want - pos, pos)
            elif age >= 50:
                self.state = "exit"
                self.fast_exit = False
            elif age >= 10 and (trade_pnl > 4.0 * scale or
                                (self.peak_pnl > 2.5 * scale and trade_pnl < 0.5 * self.peak_pnl)):
                # grab the profit fast
                self.state = "exit"
                self.fast_exit = False

        if self.state == "build":
            want = self.d * self.target
            delta = want - pos
            chunk = 30 if abs(z) >= 3.0 else 20
            if abs(delta) <= 2 or self.d * pos >= self.target:
                self.state = "hold"
            else:
                delta = max(-chunk, min(chunk, delta))
                return self._market(delta, pos)

        if self.state == "hold":
            trade_pnl = equity - self.entry_equity
            cap = self.max_pos if mult >= 0.99 else full_target
            floor_size = max(5, int(self.target * 0.3))
            mag = abs(pos)
            delta = 0
            if self.d * move3 > 0.5 * sigma and mag < cap:
                delta = self.d * min(5, cap - mag)  # pyramid on continuation
            elif self.d * move3 < -0.5 * sigma and mag > floor_size:
                delta = -self.d * min(5, mag - floor_size)  # trim when it stalls
            elif step - self.last_change >= 2:
                if trade_pnl > 0 and mag > floor_size:
                    delta = -self.d * 3
                elif mag < cap:
                    delta = self.d * 3
                elif mag > 0:
                    delta = -self.d * 3
            if pos != 0 and self._sign(pos) != self.d:
                delta = -pos
            if delta != 0:
                orders = self._market(delta, pos)
            return orders

        # ---------- EXIT ----------
        if self.state == "exit":
            if pos == 0:
                self.state = "flat"
                self.fast_exit = False
                return []
            if strong_dir != 0 and strong_dir == -self._sign(pos):
                self._start_trade(strong_dir, full_target, step, equity)
                want = self.d * min(self.target, 20)
                return self._market(want - pos, pos)
            if self.fast_exit:
                delta = -pos
            else:
                delta = -self._sign(pos) * min(abs(pos), 20)
            return self._market(delta, pos)

        return orders
