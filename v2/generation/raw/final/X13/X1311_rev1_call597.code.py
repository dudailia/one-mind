# Strategy: Quote-revision decomposition trader that splits each step's touch movement into liquidity-provision improvements (bid stepping up / ask stepping down) which it follows and liquidity-withdrawal retreats (bid pulling down / ask pulling up) which it fades, accumulates that net signal in a ~7-step decaying memory normalised by its own RMS, and steps inventory toward the resulting target with small market orders plus passive touch quotes.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_bid = None
        self.prev_ask = None
        self.mem = 0.0
        self.mem_alpha = 0.15        # ~7-step memory of quote-revision signal
        self.rms = 1.0               # running RMS of memory, for normalisation
        self.rms_alpha = 0.02
        self.withdraw_w = 0.8        # weight on fading withdrawal moves
        self.target_frac = 0.8
        self.clip_ticks = 5.0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)
        pos = int(obs.get("position", 0) or 0)
        if best_bid <= 0 or best_ask <= 0 or best_ask < best_bid:
            return []
        tick = self.tick

        if self.prev_bid is None:
            self.prev_bid, self.prev_ask = best_bid, best_ask
            return []

        db = (best_bid - self.prev_bid) / tick
        da = (best_ask - self.prev_ask) / tick
        c = self.clip_ticks
        db = max(-c, min(c, db))
        da = max(-c, min(c, da))
        self.prev_bid, self.prev_ask = best_bid, best_ask

        # improvements: bid up (bullish), ask down (bearish) -> follow
        improve = max(db, 0.0) + min(da, 0.0)
        # withdrawals: bid down (bearish move), ask up (bullish move) -> fade
        withdraw = min(db, 0.0) + max(da, 0.0)
        raw = improve - self.withdraw_w * withdraw

        self.mem += self.mem_alpha * (raw - self.mem)
        self.rms += self.rms_alpha * (self.mem * self.mem - self.rms)
        sd = math.sqrt(max(self.rms, 1e-4))
        z = max(-4.0, min(4.0, self.mem / sd))

        target = self.target_frac * self.max_pos * math.tanh(z / 1.3)
        target = int(round(max(-self.max_pos, min(self.max_pos, target))))

        orders = []
        diff = target - pos
        spread = best_ask - best_bid

        if abs(diff) >= 3:
            mq = int(min(self.max_qty, max(1, math.ceil(abs(diff) * 0.5))))
            side = "buy" if diff > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": mq})
            diff -= mq if diff > 0 else -mq

        improve_px = tick if spread > 2 * tick + 1e-9 else 0.0
        if diff > 0:
            q = int(min(self.max_qty, max(1, abs(diff))))
            if pos + q <= self.max_pos:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(best_bid + improve_px, 2), "qty": q})
        elif diff < 0:
            q = int(min(self.max_qty, max(1, abs(diff))))
            if pos - q >= -self.max_pos:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(best_ask - improve_px, 2), "qty": q})
        else:
            qb = 2 if z > 0 else 1
            qa = 2 if z < 0 else 1
            if pos + qb <= self.max_pos:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(best_bid, 2), "qty": qb})
            if pos - qa >= -self.max_pos:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(best_ask, 2), "qty": qa})

        return orders[: self.max_orders]
