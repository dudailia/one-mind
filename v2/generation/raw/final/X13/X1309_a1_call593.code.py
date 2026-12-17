# Strategy: Block-print follower that isolates only unusually large individual trade prints (above a rolling 85th-percentile size threshold), accumulates their signed, size-scaled direction into a slowly decaying ~40-step "informed flow" signal, and steps inventory toward a tanh-shaped target, using market orders when spreads are normal and touch-priced limits when spreads blow out.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = params.get("tick_size", 0.01)
        self.max_pos = params.get("max_position", 100)
        self.max_qty = params.get("max_order_qty", 10)
        self.max_orders = params.get("max_orders_per_tick", 10)

        self.prev_trades = []
        self.sizes = []
        self.size_cap = 400
        self.thr = None

        self.half_life = 40.0
        self.decay = 0.5 ** (1.0 / self.half_life)
        self.block_acc = 0.0

        self.sig_var = 1e-6
        self.var_alpha = 1.0 / 300.0

        self.spreads = []
        self.spread_cap = 200

        self.idle = 0
        self.last_pos = 0
        self.nudge_dir = 1

    def _new_trades(self, cur):
        prev = self.prev_trades
        if not prev:
            return cur
        n = min(len(prev), len(cur))
        for k in range(n, 0, -1):
            if prev[-k:] == cur[:k]:
                return cur[k:]
        return cur

    def on_tick(self, obs: dict) -> list:
        orders = []
        pos = int(obs.get("position", 0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        spread = obs.get("spread", 0.0) or 0.0

        tp = obs.get("trade_prices", []) or []
        tv = obs.get("trade_volumes", []) or []
        m = min(len(tp), len(tv))
        cur = [(float(tp[i]), float(tv[i])) for i in range(len(tp) - m, len(tp))] if m > 0 else []
        new = self._new_trades(cur)
        self.prev_trades = cur

        # update size distribution
        for _, v in new:
            av = abs(v)
            if av > 0:
                self.sizes.append(av)
        if len(self.sizes) > self.size_cap:
            self.sizes = self.sizes[-self.size_cap:]
        if len(self.sizes) >= 20:
            self.thr = float(np.percentile(self.sizes, 85))
        elif self.sizes:
            self.thr = max(self.sizes)

        # decay and add block prints only
        self.block_acc *= self.decay
        if self.thr and self.thr > 0:
            for _, v in new:
                av = abs(v)
                if av >= self.thr and av > 0:
                    w = math.sqrt(av / self.thr)
                    self.block_acc += (1.0 if v > 0 else -1.0) * w

        self.sig_var = (1 - self.var_alpha) * self.sig_var + self.var_alpha * self.block_acc ** 2
        z = self.block_acc / math.sqrt(self.sig_var + 1e-9)

        target = int(round(math.tanh(z / 1.5) * self.max_pos))
        target = max(-self.max_pos, min(self.max_pos, target))

        # spread regime
        if spread and spread > 0:
            self.spreads.append(spread)
            if len(self.spreads) > self.spread_cap:
                self.spreads = self.spreads[-self.spread_cap:]
        med_spread = float(np.median(self.spreads)) if self.spreads else spread
        wide = med_spread > 0 and spread > 2.5 * med_spread

        # track idleness
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        diff = target - pos
        if abs(diff) >= 2:
            qty = int(min(self.max_qty, max(1, math.ceil(abs(diff) * 0.3))))
            side = "buy" if diff > 0 else "sell"
            if wide and best_bid is not None and best_ask is not None:
                px = best_ask if side == "buy" else best_bid
                orders.append({"side": side, "type": "limit",
                               "price": round(px, 2), "qty": qty})
            else:
                orders.append({"side": side, "type": "market", "qty": qty})
        elif self.idle >= 2:
            # keep active: small nudge around target
            if abs(pos) >= self.max_pos:
                side = "sell" if pos > 0 else "buy"
            else:
                if diff != 0:
                    side = "buy" if diff > 0 else "sell"
                else:
                    side = "buy" if self.nudge_dir > 0 else "sell"
                    self.nudge_dir = -self.nudge_dir
            orders.append({"side": side, "type": "market", "qty": 1})

        # passive quote around the target to earn some spread while drifting
        if best_bid is not None and best_ask is not None and len(orders) < self.max_orders:
            if pos < target and pos < self.max_pos:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(best_bid, 2), "qty": 2})
            elif pos > target and pos > -self.max_pos:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(best_ask, 2), "qty": 2})

        return orders[: self.max_orders]
