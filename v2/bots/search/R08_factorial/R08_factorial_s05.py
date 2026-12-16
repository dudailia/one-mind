# Strategy: Computes multi-level order-flow imbalance from step-to-step changes in visible bid/ask depth, smooths and z-scores it, and fades it by holding a contrarian position for roughly 50-300 steps, adjusting toward the target with passive touch quotes and small market orders so the position changes frequently.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_bids = None
        self.prev_asks = None
        self.level_w = [1.0, 0.7, 0.5, 0.35, 0.25]

        # signal state
        self.a_fast = 2.0 / (60.0 + 1.0)
        self.a_var = 2.0 / (500.0 + 1.0)
        self.s = 0.0
        self.s_var = 0.0
        self.n_obs = 0
        self.warmup = 40

        # regime state
        self.direction = 0
        self.entry_step = -10**9
        self.exit_step = -10**9
        self.min_hold = 50
        self.max_hold = 300
        self.entry_z = 0.6
        self.cooldown = 3
        self.size_frac = 0.5

        # activity tracking
        self.last_pos = None
        self.idle = 0

    # ---------- signal ----------
    def _level_ofi(self, pb0, qb0, pb1, qb1, pa0, qa0, pa1, qa1):
        e = 0.0
        if pb1 is not None and pb0 is not None:
            if pb1 >= pb0 - 1e-9:
                e += qb1
            if pb1 <= pb0 + 1e-9:
                e -= qb0
        if pa1 is not None and pa0 is not None:
            if pa1 <= pa0 + 1e-9:
                e -= qa1
            if pa1 >= pa0 - 1e-9:
                e += qa0
        return e

    def _ofi(self, bids, asks):
        if self.prev_bids is None or self.prev_asks is None:
            return 0.0
        total = 0.0
        n = min(5, max(len(bids), len(self.prev_bids), len(asks), len(self.prev_asks)))
        for i in range(n):
            pb0, qb0 = (self.prev_bids[i] if i < len(self.prev_bids) else (None, 0.0))
            pb1, qb1 = (bids[i] if i < len(bids) else (None, 0.0))
            pa0, qa0 = (self.prev_asks[i] if i < len(self.prev_asks) else (None, 0.0))
            pa1, qa1 = (asks[i] if i < len(asks) else (None, 0.0))
            total += self.level_w[i] * self._level_ofi(pb0, qb0, pb1, qb1, pa0, qa0, pa1, qa1)
        return total

    @staticmethod
    def _clean(levels):
        out = []
        if not levels:
            return out
        for lv in levels[:5]:
            try:
                p = float(lv[0])
                q = float(lv[1])
            except Exception:
                continue
            if math.isfinite(p) and math.isfinite(q) and p > 0:
                out.append((p, max(q, 0.0)))
        return out

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        bids = self._clean(obs.get("bids", []))
        asks = self._clean(obs.get("asks", []))

        # activity tracking
        if self.last_pos is None or pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # update signal from depth changes
        ofi = self._ofi(bids, asks)
        self.prev_bids = bids
        self.prev_asks = asks
        if not math.isfinite(ofi):
            ofi = 0.0
        self.s += self.a_fast * (ofi - self.s)
        self.s_var += self.a_var * (self.s * self.s - self.s_var)
        self.n_obs += 1
        z = 0.0
        if self.n_obs > self.warmup and self.s_var > 1e-12:
            z = self.s / math.sqrt(self.s_var)
            z = max(-4.0, min(4.0, z))

        # regime logic (fade: direction opposite to signal)
        held = step - self.entry_step
        if self.direction == 0:
            if self.n_obs > self.warmup and step - self.exit_step >= self.cooldown and abs(z) > self.entry_z:
                self.direction = -1 if z > 0 else 1
                self.entry_step = step
                self.size_frac = min(1.0, 0.45 + 0.2 * abs(z))
        else:
            fading_signal_reversed = (-self.direction * z) < -0.3  # signal now points with our position
            if held >= self.max_hold or (held >= self.min_hold and fading_signal_reversed):
                if held >= self.min_hold and abs(z) > self.entry_z + 0.4 and fading_signal_reversed:
                    # flip directly to fade the new signal
                    self.direction = -1 if z > 0 else 1
                    self.entry_step = step
                    self.size_frac = min(1.0, 0.45 + 0.2 * abs(z))
                else:
                    self.direction = 0
                    self.exit_step = step
            else:
                # scale size with conviction while holding
                if held >= 10:
                    self.size_frac += 0.05 * (min(1.0, 0.45 + 0.2 * max(0.0, -self.direction * z)) - self.size_frac)
                    self.size_frac = max(0.3, min(1.0, self.size_frac))

        base_target = int(round(self.direction * self.size_frac * self.max_pos))
        # small deterministic wiggle around target to keep inventory turning over
        wiggle = 3 if ((step // 5) % 2 == 0) else -3
        target = base_target + wiggle
        target = max(-self.max_pos, min(self.max_pos, target))

        if not bids or not asks:
            # no book: only use market orders if necessary
            gap = target - pos
            if abs(gap) >= 1 and self.idle >= 2:
                q = min(self.max_qty, abs(gap))
                return [{"side": "buy" if gap > 0 else "sell", "type": "market", "qty": int(q)}]
            return []

        best_bid = bids[0][0]
        best_ask = asks[0][0]
        spread = best_ask - best_bid

        orders = []
        gap = target - pos
        if gap != 0:
            side = "buy" if gap > 0 else "sell"
            agap = abs(gap)
            if agap > 20 or (self.idle >= 2):
                # aggressive: catch up quickly on regime changes or break idleness
                q = min(self.max_qty, agap) if agap > 20 else min(3, agap)
                orders.append({"side": side, "type": "market", "qty": int(q)})
                rem = agap - q
            else:
                rem = agap
            if rem > 0:
                q = int(min(self.max_qty, rem))
                if side == "buy":
                    px = best_bid + self.tick if spread > 1.5 * self.tick else best_bid
                    px = min(px, best_ask - self.tick) if spread > 1.5 * self.tick else px
                else:
                    px = best_ask - self.tick if spread > 1.5 * self.tick else best_ask
                    px = max(px, best_bid + self.tick) if spread > 1.5 * self.tick else px
                px = round(round(px / self.tick) * self.tick, 2)
                orders.append({"side": side, "type": "limit", "price": float(px), "qty": q})
        elif self.idle >= 2:
            # exactly on target but idle: nudge one share toward base target / away from limit
            if pos < base_target or pos <= -self.max_pos + 1:
                orders.append({"side": "buy", "type": "market", "qty": 1})
            else:
                orders.append({"side": "sell", "type": "market", "qty": 1})

        # enforce position limits on combined orders
        final = []
        proj = pos
        for o in orders[: self.max_orders]:
            q = int(o["qty"])
            if o["side"] == "buy":
                q = min(q, self.max_pos - proj)
                if q <= 0:
                    continue
                proj += q
            else:
                q = min(q, self.max_pos + proj)
                if q <= 0:
                    continue
                proj -= q
            o["qty"] = int(q)
            final.append(o)
        return final
