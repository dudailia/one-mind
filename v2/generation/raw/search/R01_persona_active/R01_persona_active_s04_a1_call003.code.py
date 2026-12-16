# Strategy: Volatility-budgeted trend follower that sizes positions inversely to measured risk, cuts exposure on drawdowns, and rebalances in small, frequent, worst-case-checked steps while quoting tiny passive orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Risk officer settings: low appetite, never use the full limit
        self.gross_cap = int(0.6 * self.max_pos)
        self.deadband = 3

        # Volatility estimates (EWMA of squared log returns)
        self.fast_lam = 0.97
        self.slow_lam = 0.995
        self.var_fast = None
        self.var_slow = None

        # Trend estimates (slow, "weeks to months" analogue)
        self.ema_fast = None
        self.ema_slow = None
        self.a_fast = 2.0 / (40 + 1)
        self.a_slow = 2.0 / (160 + 1)

        self.last_mid = None
        self.peak_equity = None
        self.cooldown = 0
        self.last_pos = 0
        self.steps_since_change = 0
        self.flip = 1

    def _clamp_band(self, price, ref):
        lo = ref * 0.955
        hi = ref * 1.045
        p = min(max(price, lo), hi)
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0) or 0.0)
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        if mid <= 0:
            return []

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        best_bid = float(obs.get("best_bid") or (bids[0][0] if bids else mid - self.tick))
        best_ask = float(obs.get("best_ask") or (asks[0][0] if asks else mid + self.tick))
        if best_bid <= 0:
            best_bid = mid - self.tick
        if best_ask <= 0 or best_ask <= best_bid:
            best_ask = best_bid + self.tick

        trades = obs.get("trade_prices") or []
        ref = float(np.mean(trades)) if len(trades) > 0 else mid

        # Track whether position changed (activity bookkeeping)
        if pos != self.last_pos:
            self.steps_since_change = 0
        else:
            self.steps_since_change += 1
        self.last_pos = pos

        # ---------- Measure risk ----------
        if self.last_mid is not None and self.last_mid > 0:
            r = math.log(mid / self.last_mid)
            r2 = r * r
            if self.var_fast is None:
                self.var_fast = max(r2, 1e-8)
                self.var_slow = max(r2, 1e-8)
            else:
                self.var_fast = self.fast_lam * self.var_fast + (1 - self.fast_lam) * r2
                self.var_slow = self.slow_lam * self.var_slow + (1 - self.slow_lam) * r2
        self.last_mid = mid

        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
        else:
            self.ema_fast += self.a_fast * (mid - self.ema_fast)
            self.ema_slow += self.a_slow * (mid - self.ema_slow)

        vol = math.sqrt(self.var_fast) if self.var_fast else 1e-4
        base_vol = math.sqrt(self.var_slow) if self.var_slow else vol
        vol = max(vol, 1e-5)
        base_vol = max(base_vol, 1e-5)

        # ---------- Drawdown control ----------
        equity = cash + pos * mid
        if self.peak_equity is None or equity > self.peak_equity:
            self.peak_equity = equity
        dd = self.peak_equity - equity
        dd_unit = self.max_pos * mid * 0.01  # loss of a 1% move on a full book
        if dd > 4.0 * dd_unit and self.cooldown == 0:
            self.cooldown = 120
            self.peak_equity = equity  # reset after de-risking
        if self.cooldown > 0:
            self.cooldown -= 1
            dd_mult = 0.0
        elif dd > 2.0 * dd_unit:
            dd_mult = 0.5
        else:
            dd_mult = 1.0

        # ---------- Target exposure from volatility budget ----------
        step = int(obs.get("step", 0))
        warm = step >= 30
        vol_scale = min(1.0, max(0.2, base_vol / vol))
        level_sd = mid * vol * math.sqrt(40.0)
        z = (self.ema_fast - self.ema_slow) / max(level_sd, self.tick)
        signal = math.tanh(z) if warm else 0.0

        target = signal * self.gross_cap * vol_scale * dd_mult

        # Worst case first: 3-sigma move over a 50-step horizon must stay inside budget
        worst_move = 3.0 * vol * math.sqrt(50.0) * mid
        loss_budget = 1.5 * dd_unit
        if worst_move > 0:
            cap = loss_budget / worst_move
            target = max(-cap, min(cap, target))
        target = int(round(max(-self.gross_cap, min(self.gross_cap, target))))

        orders = []
        diff = target - pos

        # ---------- Rebalance toward target (marketable limits) ----------
        if abs(diff) >= self.deadband:
            remaining = abs(diff)
            side = "buy" if diff > 0 else "sell"
            px = best_ask if side == "buy" else best_bid
            px = self._clamp_band(px, ref)
            # trade in measured steps, never more than 2 clips per step
            for _ in range(2):
                if remaining <= 0 or len(orders) >= self.max_orders:
                    break
                q = min(self.max_qty, remaining)
                orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
                remaining -= q
        elif self.steps_since_change >= 2:
            # Keep the book alive with a tiny, risk-reducing nudge
            if diff != 0:
                side = "buy" if diff > 0 else "sell"
            elif pos != 0:
                side = "sell" if pos > 0 else "buy"
            else:
                side = "buy" if self.flip > 0 else "sell"
                self.flip = -self.flip
            px = best_ask if side == "buy" else best_bid
            px = self._clamp_band(px, ref)
            orders.append({"side": side, "type": "limit", "price": px, "qty": 1})

        # ---------- Small passive quotes, skewed toward target ----------
        qq = max(1, int(round(3 * vol_scale * max(dd_mult, 0.34))))
        bid_px = self._clamp_band(best_bid, ref)
        ask_px = self._clamp_band(best_ask, ref)
        dev = pos - target
        if len(orders) < self.max_orders and dev < 5 and pos + qq <= self.gross_cap:
            if not any(o["side"] == "sell" for o in orders):
                orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": qq})
        if len(orders) < self.max_orders and dev > -5 and pos - qq >= -self.gross_cap:
            if not any(o["side"] == "buy" for o in orders):
                orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": qq})

        # Final position-limit sanity check
        clean = []
        proj_long = pos
        proj_short = pos
        for o in orders[: self.max_orders]:
            q = int(min(self.max_qty, o["qty"]))
            if o["side"] == "buy":
                q = min(q, self.max_pos - proj_long)
                if q <= 0:
                    continue
                proj_long += q
            else:
                q = min(q, self.max_pos + proj_short)
                if q <= 0:
                    continue
                proj_short -= q
            o["qty"] = int(q)
            clean.append(o)
        return clean
