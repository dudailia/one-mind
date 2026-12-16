# Strategy: Multi-level order-flow-imbalance (OFI) momentum trader that measures queue depletion/replenishment at the top three book levels between steps, scales it by realized volatility, fades moves that stretch toward the exchange price-band edge, and executes toward the resulting target with a mix of passive touch quotes and small market orders.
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
        self.level_w = [1.0, 0.6, 0.35]

        self.ofi_var = 1.0
        self.ofi_fast = 0.0
        self.ofi_slow = 0.0

        self.ret_var = 1e-6
        self.prev_mid = None

        self.ref_len = 300
        self.ref_buf = np.zeros(self.ref_len)
        self.ref_n = 0
        self.ref_idx = 0
        self.ref_sum = 0.0

        self.last_pos = 0
        self.idle_steps = 0

    # ---------- helpers ----------
    def _round_px(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _level_ofi(self, pb0, qb0, pa0, qa0, pb1, qb1, pa1, qa1):
        e = 0.0
        if pb1 >= pb0:
            e += qb1
        if pb1 <= pb0:
            e -= qb0
        if pa1 <= pa0:
            e -= qa1
        if pa1 >= pa0:
            e += qa0
        return e

    def _update_ref(self, price):
        if self.ref_n < self.ref_len:
            self.ref_n += 1
        else:
            self.ref_sum -= self.ref_buf[self.ref_idx]
        self.ref_buf[self.ref_idx] = price
        self.ref_sum += price
        self.ref_idx = (self.ref_idx + 1) % self.ref_len
        return self.ref_sum / self.ref_n

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        bids = list(obs.get("bids") or [])
        asks = list(obs.get("asks") or [])
        pos = int(obs.get("position", 0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)

        if not bids or not asks or mid <= 0 or best_bid <= 0 or best_ask <= 0:
            self.prev_bids, self.prev_asks = None, None
            return []

        spread = best_ask - best_bid
        tp = obs.get("trade_prices") or []
        last_px = float(tp[-1]) if tp else mid
        ref = self._update_ref(last_px)

        # --- realized volatility of mid returns ---
        if self.prev_mid is not None and self.prev_mid > 0:
            r = math.log(mid / self.prev_mid)
            self.ret_var = 0.97 * self.ret_var + 0.03 * r * r
        self.prev_mid = mid
        vol = math.sqrt(max(self.ret_var, 1e-12))

        # --- multi-level OFI ---
        ofi = 0.0
        if self.prev_bids is not None:
            nlev = min(3, len(bids), len(asks), len(self.prev_bids), len(self.prev_asks))
            for i in range(nlev):
                pb0, qb0 = self.prev_bids[i]
                pa0, qa0 = self.prev_asks[i]
                pb1, qb1 = bids[i]
                pa1, qa1 = asks[i]
                ofi += self.level_w[i] * self._level_ofi(
                    float(pb0), float(qb0), float(pa0), float(qa0),
                    float(pb1), float(qb1), float(pa1), float(qa1))
        self.prev_bids = [(float(p), float(q)) for p, q in bids[:3]]
        self.prev_asks = [(float(p), float(q)) for p, q in asks[:3]]

        self.ofi_var = 0.98 * self.ofi_var + 0.02 * ofi * ofi
        z = ofi / math.sqrt(max(self.ofi_var, 1e-9))
        z = max(-4.0, min(4.0, z))
        self.ofi_fast = 0.75 * self.ofi_fast + 0.25 * z
        self.ofi_slow = 0.95 * self.ofi_slow + 0.05 * z

        # persistence-weighted OFI signal: fast flow, confirmed by slower flow
        sig = 0.7 * self.ofi_fast + 0.3 * self.ofi_slow * 2.0

        # --- price-band edge fade ---
        dev = (mid - ref) / ref if ref > 0 else 0.0
        band_term = 0.0
        if self.ref_n > 50:
            adev = abs(dev)
            if adev > 0.025:
                band_term = -math.copysign(min(1.0, (adev - 0.025) / 0.02), dev) * 1.5

        # --- volatility scaling: smaller in turbulent markets ---
        vol_ticks = vol * mid / self.tick
        vol_scale = 1.0 / (1.0 + max(0.0, vol_ticks - 2.0) * 0.25)

        raw = math.tanh(0.8 * sig + band_term)
        target = int(round(raw * self.max_pos * vol_scale))
        target = max(-self.max_pos, min(self.max_pos, target))

        # --- idle tracking ---
        if pos == self.last_pos:
            self.idle_steps += 1
        else:
            self.idle_steps = 0
        self.last_pos = pos

        orders = []
        gap = target - pos

        # passive prices: improve inside wide spreads, else join touch
        if spread > 2.5 * self.tick:
            bid_px = self._round_px(best_bid + self.tick)
            ask_px = self._round_px(best_ask - self.tick)
        else:
            bid_px = self._round_px(best_bid)
            ask_px = self._round_px(best_ask)
        if bid_px >= ask_px:
            bid_px = self._round_px(best_bid)
            ask_px = self._round_px(best_ask)

        if abs(gap) >= 5 or (self.idle_steps >= 2 and gap != 0):
            q = min(self.max_qty, abs(gap))
            side = "buy" if gap > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": int(q)})
            rem = abs(gap) - q
            if rem > 0:
                if side == "buy":
                    orders.append({"side": "buy", "type": "limit", "price": bid_px,
                                   "qty": int(min(self.max_qty, rem))})
                else:
                    orders.append({"side": "sell", "type": "limit", "price": ask_px,
                                   "qty": int(min(self.max_qty, rem))})
        elif self.idle_steps >= 3:
            # forced activity: lean one lot with signal (or toward flat if at limit)
            if raw >= 0 and pos < self.max_pos:
                orders.append({"side": "buy", "type": "market", "qty": 1})
            elif raw < 0 and pos > -self.max_pos:
                orders.append({"side": "sell", "type": "market", "qty": 1})
            else:
                side = "sell" if pos > 0 else "buy"
                orders.append({"side": side, "type": "market", "qty": 1})
        else:
            # passive work toward target with skewed two-sided quotes
            buy_q = 2 + max(0, gap)
            sell_q = 2 + max(0, -gap)
            if pos + buy_q > self.max_pos:
                buy_q = max(0, self.max_pos - pos)
            if pos - sell_q < -self.max_pos:
                sell_q = max(0, pos + self.max_pos)
            if buy_q > 0:
                orders.append({"side": "buy", "type": "limit", "price": bid_px,
                               "qty": int(min(self.max_qty, buy_q))})
            if sell_q > 0:
                orders.append({"side": "sell", "type": "limit", "price": ask_px,
                               "qty": int(min(self.max_qty, sell_q))})

        return orders[: self.max_orders]
