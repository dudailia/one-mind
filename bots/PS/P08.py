import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = params.get("tick_size", 0.01)
        self.max_pos = params.get("max_position", 100)
        self.max_qty = params.get("max_order_qty", 10)
        self.max_orders = params.get("max_orders_per_tick", 10)
        self.last_trade_len = 0
        self.last_step_seen = -1
        self.entry_price = None
        self.peak_price = None
        self.trough_price = None
        self.flow_hist = []
        self.cooldown = 0

    def _clip(self, x):
        return max(-self.max_pos, min(self.max_pos, x))

    def _orders_for(self, side, qty, kind="market", price=None):
        out = []
        qty = int(qty)
        while qty > 0 and len(out) < self.max_orders:
            q = min(qty, self.max_qty)
            o = {"side": side, "type": kind, "qty": q}
            if kind == "limit":
                o["price"] = round(price, 2)
            out.append(o)
            qty -= q
        return out

    def on_tick(self, obs: dict) -> list[dict]:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        pos = int(obs["position"])
        mid = float(obs["mid"])
        bb = obs["best_bid"]
        ba = obs["best_ask"]
        tp = list(obs.get("trade_prices", []))
        tv = list(obs.get("trade_volumes", []))
        bids = obs.get("bids", [])
        asks = obs.get("asks", [])

        if self.cooldown > 0:
            self.cooldown -= 1

        # Operator footprint: recent signed flow vs. baseline
        n = len(tv)
        if n >= 10:
            vols = np.array(tv, dtype=float)
            recent = vols[-8:]
            base = np.abs(vols[:-8]).mean() + 1e-9 if n > 8 else 1.0
            net_recent = recent.sum()
            abs_recent = np.abs(recent).mean()
            surge = abs_recent / base
            buy_frac = (recent > 0).mean()
            # large-print detection
            big = np.abs(vols) > (np.abs(vols).mean() + 1.5 * np.abs(vols).std())
            big_recent = big[-8:]
            big_net = recent[big_recent].sum() if big_recent.any() else 0.0
        else:
            net_recent = 0.0
            surge = 1.0
            buy_frac = 0.5
            big_net = 0.0

        # Book pressure
        bq = sum(q for _, q in bids[:3]) if bids else 0
        aq = sum(q for _, q in asks[:3]) if asks else 0
        imb = (bq - aq) / (bq + aq + 1e-9)

        # price momentum
        mom = 0.0
        if len(tp) >= 10:
            mom = tp[-1] - np.mean(tp[-10:])

        score = 0.0
        score += 1.0 * np.sign(big_net) * min(abs(big_net) / 20.0, 1.5)
        score += 0.8 * (buy_frac - 0.5) * 2 * min(surge, 2.5) / 2.5 * 2
        score += 0.8 * imb
        score += 1.0 * np.tanh(mom / (4 * self.tick))
        self.flow_hist.append(score)
        if len(self.flow_hist) > 6:
            self.flow_hist.pop(0)
        smooth = float(np.mean(self.flow_hist))

        orders = []

        # Track extremes for exit on distribution
        if pos > 0:
            self.peak_price = mid if self.peak_price is None else max(self.peak_price, mid)
            self.trough_price = None
        elif pos < 0:
            self.trough_price = mid if self.trough_price is None else min(self.trough_price, mid)
            self.peak_price = None
        else:
            self.peak_price = None
            self.trough_price = None
            self.entry_price = None

        # Exits: operator starts distributing / trailing stop
        if pos > 0:
            stop_hit = self.peak_price is not None and mid < self.peak_price - 6 * self.tick
            loss_hit = self.entry_price is not None and mid < self.entry_price - 8 * self.tick
            if smooth < -0.2 or stop_hit or loss_hit:
                orders += self._orders_for("sell", pos, "market")
                self.cooldown = 3
                return orders[: self.max_orders]
        elif pos < 0:
            stop_hit = self.trough_price is not None and mid > self.trough_price + 6 * self.tick
            loss_hit = self.entry_price is not None and mid > self.entry_price + 8 * self.tick
            if smooth > 0.2 or stop_hit or loss_hit:
                orders += self._orders_for("buy", -pos, "market")
                self.cooldown = 3
                return orders[: self.max_orders]

        # Entries: buy behind the big man, pyramid while he keeps buying
        if self.cooldown == 0:
            if smooth > 0.5:
                room = self.max_pos - pos
                size = int(min(room, self.max_qty * (2 if smooth > 1.0 else 1)))
                if size > 0:
                    orders += self._orders_for("buy", size, "market")
                    if pos <= 0 or self.entry_price is None:
                        self.entry_price = ba
                    else:
                        self.entry_price = 0.7 * self.entry_price + 0.3 * ba
            elif smooth < -0.8:
                # only short on strong distribution, smaller conviction
                room = self.max_pos + pos
                size = int(min(room, self.max_qty))
                if size > 0:
                    orders += self._orders_for("sell", size, "market")
                    if pos >= 0 or self.entry_price is None:
                        self.entry_price = bb
                    else:
                        self.entry_price = 0.7 * self.entry_price + 0.3 * bb
            else:
                # idle: passive scalp to earn spread, lean with flow, flatten inventory
                if abs(pos) < self.max_pos * 0.5:
                    lean = 1 if smooth > 0.1 else (-1 if smooth < -0.1 else 0)
                    if lean >= 0 and bb is not None:
                        orders += self._orders_for("buy", 3, "limit", bb)
                    if lean <= 0 and ba is not None:
                        orders += self._orders_for("sell", 3, "limit", ba)

        return orders[: self.max_orders]
