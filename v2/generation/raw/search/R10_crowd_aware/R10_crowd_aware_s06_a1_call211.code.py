# Strategy: Trades "absorption" divergences, buying when aggressive selling fails to push the price down and selling when aggressive buying fails to lift it, by holding a smoothed target position built from the gap between signed trade flow and normalized price impact.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.window = 20
        self.sig_ema = 0.0
        self.alpha = 0.25
        self.last_pos = 0
        self.idle = 0
        self.nudge_dir = 1

    def _signal(self, prices, vols):
        n = min(len(prices), len(vols))
        if n < 8:
            return 0.0
        w = min(self.window, n)
        p = np.asarray(prices[-w:], dtype=float)
        v = np.asarray(vols[-w:], dtype=float)
        absv = np.abs(v).sum()
        if absv <= 0:
            return 0.0
        flow = float(v.sum() / absv)
        full = np.asarray(prices[-n:], dtype=float)
        diffs = np.diff(full)
        sd = float(np.std(diffs)) if diffs.size > 1 else 0.0
        sd = max(sd, self.tick)
        dp = (p[-1] - p[0]) / (sd * math.sqrt(max(w - 1, 1)))
        impact = math.tanh(dp)
        # Positive when price outran (or resisted) the flow in the up direction
        # i.e. sellers were absorbed -> buy; buyers absorbed -> sell.
        return impact - flow

    def on_tick(self, obs: dict) -> list:
        orders = []
        pos = int(obs.get("position", 0))
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)
        prices = obs.get("trade_prices", []) or []
        vols = obs.get("trade_volumes", []) or []

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        raw = self._signal(prices, vols)
        self.sig_ema = (1 - self.alpha) * self.sig_ema + self.alpha * raw
        s = max(-1.0, min(1.0, 1.4 * self.sig_ema))
        target = int(round(self.max_pos * s))
        target = max(-self.max_pos, min(self.max_pos, target))
        gap = target - pos

        have_book = best_bid > 0 and best_ask > 0 and best_ask > best_bid

        if abs(gap) >= 6:
            qty = min(abs(gap), self.max_qty)
            side = "buy" if gap > 0 else "sell"
            orders.append({"side": side, "type": "market", "qty": int(qty)})
            rem = abs(gap) - qty
            if rem > 0 and have_book:
                q2 = min(rem, self.max_qty)
                px = best_bid if gap > 0 else best_ask
                orders.append({"side": side, "type": "limit",
                               "price": round(px, 2), "qty": int(q2)})
        elif gap != 0:
            side = "buy" if gap > 0 else "sell"
            if self.idle >= 1 or not have_book:
                orders.append({"side": side, "type": "market", "qty": int(abs(gap))})
            else:
                px = best_bid if gap > 0 else best_ask
                orders.append({"side": side, "type": "limit",
                               "price": round(px, 2), "qty": int(max(abs(gap), 2))})
        else:
            if self.idle >= 2:
                # Keep active: lean in the signal's direction, else unwind, else alternate.
                if abs(self.sig_ema) > 0.02:
                    d = 1 if self.sig_ema > 0 else -1
                elif pos != 0:
                    d = -1 if pos > 0 else 1
                else:
                    d = self.nudge_dir
                    self.nudge_dir = -self.nudge_dir
                if abs(pos + 2 * d) > self.max_pos:
                    d = -d
                orders.append({"side": "buy" if d > 0 else "sell",
                               "type": "market", "qty": 2})

        return orders[: self.max_orders]
