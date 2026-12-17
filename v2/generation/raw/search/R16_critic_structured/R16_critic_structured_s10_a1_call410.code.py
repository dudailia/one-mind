# Strategy: Fades the deviation of the mid from a slow ~300-step trade-price anchor (the exchange reference level), scaled by long-run volatility and damped when tape trade-arrival intensity is surging, holding contrarian positions for roughly 100-250 steps while quoting passively around the target to keep inventory turning over.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_prices = []
        self.prev_vols = []
        self.anchor = None
        self.prev_mid = None
        self.var = None
        self.act_fast = None
        self.act_slow = None
        self.target_s = 0.0
        self.n = 0

    def _new_trade_count(self, prices, vols):
        pp, pv = self.prev_prices, self.prev_vols
        n_cur = len(prices)
        if not pp:
            return n_cur
        n_prev = len(pp)
        # find smallest shift k so that prev[k:] matches the head of current
        max_k = n_prev
        for k in range(0, max_k + 1):
            m = n_prev - k
            if m > n_cur:
                continue
            if m == 0:
                return n_cur
            ok = True
            for i in range(m):
                if pp[k + i] != prices[i] or pv[k + i] != vols[i]:
                    ok = False
                    break
            if ok:
                return n_cur - m
        return n_cur

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0))
        best_bid = float(obs.get("best_bid", mid))
        best_ask = float(obs.get("best_ask", mid))
        pos = int(obs.get("position", 0))
        prices = list(obs.get("trade_prices", []) or [])
        vols = list(obs.get("trade_volumes", []) or [])
        if mid <= 0 or not math.isfinite(mid):
            return []
        self.n += 1

        # --- tape: new trades this step ---
        k_new = self._new_trade_count(prices, vols)
        new_prices = prices[len(prices) - k_new:] if k_new > 0 else []
        self.prev_prices = prices
        self.prev_vols = vols

        # --- slow anchor of trade prices (~300 steps) ---
        ref_px = float(np.mean(new_prices)) if new_prices else mid
        a_anchor = 2.0 / 301.0
        if self.anchor is None:
            self.anchor = ref_px
        else:
            self.anchor += a_anchor * (ref_px - self.anchor)

        # --- long-run volatility of mid changes ---
        if self.prev_mid is not None:
            d = mid - self.prev_mid
            if self.var is None:
                self.var = max(d * d, (self.tick ** 2))
            else:
                self.var += 0.01 * (d * d - self.var)
        self.prev_mid = mid
        sig = math.sqrt(self.var) if self.var else self.tick
        sig = max(sig, 0.5 * self.tick)

        # --- trade arrival intensity regime ---
        c = float(k_new)
        if self.act_fast is None:
            self.act_fast = c
            self.act_slow = max(c, 0.5)
        else:
            self.act_fast += 0.1 * (c - self.act_fast)
            self.act_slow += (1.0 / 150.0) * (c - self.act_slow)
        act_ratio = self.act_fast / max(self.act_slow, 0.2)
        gate = 1.0 / (1.0 + max(0.0, act_ratio - 1.0))
        gate = min(1.0, max(0.3, gate))

        # --- contrarian target vs slow anchor ---
        raw_target = 0.0
        if self.n > 30:
            dev = mid - self.anchor
            z = dev / (sig * math.sqrt(60.0))
            raw_target = -self.max_pos * math.tanh(0.8 * z) * gate
        self.target_s += 0.04 * (raw_target - self.target_s)
        target = int(round(max(-self.max_pos, min(self.max_pos, self.target_s))))

        orders = []
        gap = target - pos
        spread = best_ask - best_bid
        if abs(gap) >= 3:
            qty = min(self.max_qty, max(1, abs(gap) // 2))
            if gap > 0:
                orders.append({"side": "buy", "type": "market", "qty": int(qty)})
            else:
                orders.append({"side": "sell", "type": "market", "qty": int(qty)})
        else:
            # passive quoting around the target keeps inventory turning over
            qb = 2 + max(0, gap)
            qs = 2 + max(0, -gap)
            if spread > 2.5 * self.tick:
                bid_px = round(best_bid + self.tick, 2)
                ask_px = round(best_ask - self.tick, 2)
            else:
                bid_px = round(best_bid, 2)
                ask_px = round(best_ask, 2)
            if bid_px >= ask_px:
                bid_px, ask_px = round(best_bid, 2), round(best_ask, 2)
            if pos + qb <= self.max_pos and bid_px > 0:
                orders.append({"side": "buy", "type": "limit", "price": bid_px,
                               "qty": int(min(self.max_qty, qb))})
            if pos - qs >= -self.max_pos and ask_px > 0:
                orders.append({"side": "sell", "type": "limit", "price": ask_px,
                               "qty": int(min(self.max_qty, qs))})
            # nudge toward target with a small aggressive order if stuck off target
            if gap != 0 and self.n % 1 == 0 and abs(gap) >= 2:
                side = "buy" if gap > 0 else "sell"
                orders.append({"side": side, "type": "market", "qty": 1})
        return orders[: self.max_orders]
