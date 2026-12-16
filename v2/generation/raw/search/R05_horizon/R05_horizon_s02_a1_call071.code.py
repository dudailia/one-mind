# Strategy: Short-horizon microstructure trader that combines order-book imbalance, microprice skew, signed trade flow and short-term mean reversion into one signal, enters in tranches, and exits within 1-10 steps on a time limit, stop, profit target or signal reversal.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.ema_fast = None
        self.ema_slow = None
        self.vol = None
        self.last_mid = None

        self.last_pos = 0
        self.last_ref_price = None
        self.entry_price = None
        self.entry_step = 0
        self.hold_limit = 6
        self.flat_steps = 0
        self.partial_done = False
        self.added = False
        self.base_size = 20
        self.sig_hist = []

    # ------------------------------------------------------------------ helpers
    def _clip(self, x, lo, hi):
        return lo if x < lo else (hi if x > hi else x)

    def _orders_for(self, delta, best_bid, best_ask, aggressive):
        orders = []
        if delta == 0:
            return orders
        side = "buy" if delta > 0 else "sell"
        remaining = abs(delta)
        while remaining > 0 and len(orders) < self.max_orders:
            q = min(self.max_qty, remaining)
            if aggressive:
                orders.append({"side": side, "type": "market", "qty": int(q)})
            else:
                if side == "buy":
                    px = round(best_ask + self.tick, 2)
                else:
                    px = round(best_bid - self.tick, 2)
                orders.append({"side": side, "type": "limit", "price": px, "qty": int(q)})
            remaining -= q
        return orders

    # ------------------------------------------------------------------ signal
    def _signal(self, obs, mid, best_bid, best_ask, spread):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        w = [1.0, 0.6, 0.35, 0.2, 0.1]
        bq = 0.0
        aq = 0.0
        for i, lvl in enumerate(bids[:5]):
            bq += w[i] * float(lvl[1])
        for i, lvl in enumerate(asks[:5]):
            aq += w[i] * float(lvl[1])
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        # microprice skew relative to half-spread
        micro_sig = 0.0
        if bids and asks:
            b1 = float(bids[0][1])
            a1 = float(asks[0][1])
            if b1 + a1 > 0 and spread > 0:
                micro = (best_bid * a1 + best_ask * b1) / (b1 + a1)
                micro_sig = self._clip((micro - mid) / (0.5 * spread), -1.0, 1.0)

        # signed trade flow over recent trades
        vols = obs.get("trade_volumes") or []
        flow = 0.0
        if len(vols) > 0:
            recent = np.asarray(vols[-12:], dtype=float)
            denom = np.sum(np.abs(recent))
            if denom > 0:
                wts = np.linspace(0.5, 1.0, len(recent))
                flow = float(np.sum(recent * wts) / np.sum(np.abs(recent) * wts))

        # short-term mean reversion of mid vs slow EMA, scaled by volatility
        vol = max(self.vol if self.vol is not None else self.tick, self.tick * 0.5)
        dev = (mid - self.ema_slow) / vol if self.ema_slow is not None else 0.0
        rev = -self._clip(dev / 4.0, -1.0, 1.0)

        # very short momentum (fast vs slow)
        mom = 0.0
        if self.ema_fast is not None and self.ema_slow is not None:
            mom = self._clip((self.ema_fast - self.ema_slow) / (2.0 * vol), -1.0, 1.0)

        s = 0.35 * imb + 0.25 * micro_sig + 0.25 * flow + 0.20 * rev + 0.05 * mom
        return self._clip(s, -1.0, 1.0)

    # ------------------------------------------------------------------ main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        if best_bid is None or best_ask is None:
            self.last_pos = pos
            return []
        best_bid = float(best_bid)
        best_ask = float(best_ask)
        if not (math.isfinite(best_bid) and math.isfinite(best_ask)) or best_ask <= best_bid:
            self.last_pos = pos
            return []
        mid = 0.5 * (best_bid + best_ask)
        spread = best_ask - best_bid

        # update state
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
            self.vol = self.tick
        else:
            self.ema_fast += 0.4 * (mid - self.ema_fast)
            self.ema_slow += 0.07 * (mid - self.ema_slow)
            if self.last_mid is not None:
                self.vol += 0.05 * (abs(mid - self.last_mid) - self.vol)
        self.last_mid = mid
        vol = max(self.vol, self.tick * 0.5)

        # track entry price from position changes
        prev = self.last_pos
        if pos != prev:
            ref = self.last_ref_price if self.last_ref_price is not None else mid
            if pos == 0:
                self.entry_price = None
            elif prev == 0 or (prev > 0) != (pos > 0):
                self.entry_price = ref
                self.entry_step = step - 1
                self.partial_done = False
                self.added = False
            elif abs(pos) > abs(prev) and self.entry_price is not None:
                self.entry_price = (self.entry_price * abs(prev) + ref * (abs(pos) - abs(prev))) / abs(pos)
        if pos != 0 and self.entry_price is None:
            self.entry_price = mid
            self.entry_step = step

        sig = self._signal(obs, mid, best_bid, best_ask, spread)
        self.sig_hist.append(sig)
        if len(self.sig_hist) > 20:
            self.sig_hist.pop(0)
        sig_s = 0.6 * sig + 0.4 * (sum(self.sig_hist[-3:]) / len(self.sig_hist[-3:]))

        target = pos
        aggressive = True

        if pos == 0:
            self.flat_steps += 1
            entry_thr = 0.25 if self.flat_steps <= 1 else 0.0
            if abs(sig_s) > entry_thr or self.flat_steps >= 2:
                direction = 1 if sig_s > 0 else -1
                if sig_s == 0:
                    direction = 1 if np.random.rand() < 0.5 else -1
                strength = min(1.0, abs(sig_s) / 0.6)
                self.base_size = int(10 * round((20 + 30 * strength) / 10.0))
                self.base_size = max(10, min(self.base_size, self.max_pos // 2))
                target = direction * self.base_size
                self.hold_limit = int(self._clip(3 + round(6 * strength + np.random.rand() * 2), 3, 10))
                aggressive = spread <= 2.5 * self.tick
        else:
            self.flat_steps = 0
            d = 1 if pos > 0 else -1
            age = step - self.entry_step
            ep = self.entry_price if self.entry_price is not None else mid
            pnl = (mid - ep) * d
            stop = max(3.0 * vol, 2.0 * self.tick, 0.75 * spread)
            take = max(4.0 * vol, 3.0 * self.tick, 1.25 * spread)
            aligned = sig_s * d

            if age >= self.hold_limit or pnl <= -stop or aligned < -0.35:
                # full exit; flip if strongly opposite
                if aligned < -0.45:
                    size = max(10, min(self.base_size, self.max_pos // 2))
                    target = -d * size
                    self.hold_limit = int(self._clip(3 + round(np.random.rand() * 4), 3, 8))
                else:
                    target = 0
            elif pnl >= take and not self.partial_done:
                # scale out half on profit target
                target = d * int(10 * math.floor(abs(pos) / 20.0))
                self.partial_done = True
            elif pnl >= 1.6 * take:
                target = 0
            elif not self.added and 1 <= age <= 3 and aligned > 0.2 and pnl > -0.5 * stop:
                # add a second tranche on confirmation
                add = 10 * max(1, int(round(abs(pos) / 20.0)))
                target = d * min(self.max_pos, abs(pos) + add)
                self.added = True
                aggressive = spread <= 2.5 * self.tick
            elif age >= max(2, self.hold_limit // 2) and not self.partial_done and aligned < 0.1:
                # time-based partial scale-out when the edge fades
                target = d * int(10 * math.floor(abs(pos) / 20.0))
                self.partial_done = True

        target = int(self._clip(target, -self.max_pos, self.max_pos))
        delta = target - pos
        orders = self._orders_for(delta, best_bid, best_ask, aggressive)

        if delta > 0:
            self.last_ref_price = best_ask
        elif delta < 0:
            self.last_ref_price = best_bid
        else:
            self.last_ref_price = mid
        self.last_pos = pos
        return orders
