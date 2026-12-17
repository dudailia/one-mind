# Strategy: Sweep-cost asymmetry trader that measures how many ticks it would cost to push the price up versus down by sweeping a fixed share quantity through all visible book levels, z-scores the change of that fragility asymmetry against its own ~80-step baseline, and leans toward the side where the book is cheaper to break through, executing with small market orders plus skewed passive quotes.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.sweep_qty = 30.0
        self.base_mean = 0.0
        self.base_var = 0.02
        self.fast_sig = 0.0
        self.target_s = 0.0
        self.n = 0

    def _sweep_cost(self, levels, mid, side):
        remaining = self.sweep_qty
        notional = 0.0
        last_px = None
        filled = 0.0
        for px, qty in levels:
            try:
                px = float(px)
                qty = float(qty)
            except Exception:
                continue
            if qty <= 0:
                continue
            take = min(qty, remaining)
            notional += take * px
            filled += take
            remaining -= take
            last_px = px
            if remaining <= 0:
                break
        if last_px is None:
            return None
        if remaining > 0:
            # Book too thin to absorb the sweep: extrapolate beyond the last level with a penalty
            step = 3.0 * self.tick
            px_ext = last_px + step if side == "ask" else last_px - step
            notional += remaining * px_ext
            filled += remaining
        avg = notional / filled
        cost = (avg - mid) if side == "ask" else (mid - avg)
        return max(cost / self.tick, 0.1)

    def on_tick(self, obs: dict) -> list:
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))
        if not bids or not asks:
            return []
        try:
            best_bid = float(obs.get("best_bid", bids[0][0]))
            best_ask = float(obs.get("best_ask", asks[0][0]))
        except Exception:
            return []
        if not (best_ask > best_bid > 0):
            return []
        mid = 0.5 * (best_bid + best_ask)

        c_up = self._sweep_cost(asks, mid, "ask")
        c_dn = self._sweep_cost(bids, mid, "bid")
        if c_up is None or c_dn is None:
            return []

        # Positive asym => cheaper to push price up than down (upside fragile)
        asym = (c_dn - c_up) / (c_dn + c_up + 1e-9)
        if not math.isfinite(asym):
            return []

        self.n += 1
        a_base = 1.0 / 80.0
        dev = asym - self.base_mean
        self.base_mean += a_base * dev
        self.base_var = (1 - a_base) * self.base_var + a_base * dev * dev
        sd = math.sqrt(max(self.base_var, 1e-6))
        z = dev / sd
        z = max(-4.0, min(4.0, z))
        self.fast_sig += (z - self.fast_sig) / 5.0

        warm = min(1.0, self.n / 40.0)
        raw_target = 0.85 * self.max_pos * math.tanh(self.fast_sig / 1.3) * warm
        self.target_s += (raw_target - self.target_s) * 0.35
        target = int(round(max(-self.max_pos, min(self.max_pos, self.target_s))))

        orders = []
        diff = target - pos
        if abs(diff) >= 2:
            q = min(self.max_q, max(1, int(abs(diff) * 0.5 + 0.5)))
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": q})
        elif abs(diff) == 1:
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": 1})

        # Passive quotes skewed toward the target side
        spread = best_ask - best_bid
        lean = 0.0 if self.max_pos == 0 else max(-1.0, min(1.0, diff / 20.0))
        bid_q = max(1, min(self.max_q, int(round(3 + 3 * lean))))
        ask_q = max(1, min(self.max_q, int(round(3 - 3 * lean))))
        if spread > 2.5 * self.tick:
            bid_px = best_bid + self.tick if lean > 0 else best_bid
            ask_px = best_ask - self.tick if lean < 0 else best_ask
        else:
            bid_px = best_bid
            ask_px = best_ask
        bid_px = round(round(bid_px / self.tick) * self.tick, 2)
        ask_px = round(round(ask_px / self.tick) * self.tick, 2)
        if ask_px <= bid_px:
            ask_px = round(bid_px + self.tick, 2)

        if pos + bid_q <= self.max_pos and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": bid_q})
        if pos - ask_q >= -self.max_pos and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": ask_q})

        return orders
