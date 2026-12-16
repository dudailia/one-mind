# Strategy: Trades best-level queue imbalance by building a position toward the side with less resting size at the touch, taking liquidity when the gap to target is large and quoting passively otherwise, with an idle guard that keeps the position changing.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.ema_imb = 0.0
        self.alpha = 0.35
        self.last_pos = 0
        self.idle = 0
        self.deadband = 0.08
        self.gain = 1.6

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _clip_qty(self, side, qty, pos):
        if side == "buy":
            room = self.max_pos - pos
        else:
            room = self.max_pos + pos
        return int(max(0, min(qty, room, self.max_qty)))

    def on_tick(self, obs: dict) -> list:
        orders = []
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))

        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        if not bids or not asks:
            return orders

        best_bid = float(bids[0][0])
        best_ask = float(asks[0][0])
        bq = float(bids[0][1])
        aq = float(asks[0][1])
        if len(bids) > 1:
            bq += 0.3 * float(bids[1][1])
        if len(asks) > 1:
            aq += 0.3 * float(asks[1][1])
        tot = bq + aq
        imb = (bq - aq) / tot if tot > 0 else 0.0
        # imb > 0: ask side thinner -> price likely to tick up -> lean long
        self.ema_imb = (1 - self.alpha) * self.ema_imb + self.alpha * imb

        # light trade-flow confirmation
        vols = obs.get("trade_volumes") or []
        flow = 0.0
        if vols:
            recent = np.asarray(vols[-10:], dtype=float)
            denom = np.sum(np.abs(recent))
            if denom > 0:
                flow = float(np.sum(recent) / denom)

        signal = 0.8 * self.ema_imb + 0.2 * flow

        if abs(signal) < self.deadband:
            target = int(round(pos * 0.7))
        else:
            s = max(-1.0, min(1.0, self.gain * signal))
            target = int(round(self.max_pos * s))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        n_orders = 0
        cur = pos

        # aggressive leg: large gap or idle too long
        aggressive = abs(diff) >= 12 or (self.idle >= 2 and diff != 0)
        if aggressive:
            side = "buy" if diff > 0 else "sell"
            remaining = abs(diff) if abs(diff) < 12 else abs(diff) // 2
            remaining = max(remaining, 1)
            while remaining > 0 and n_orders < 2:
                q = self._clip_qty(side, remaining, cur)
                if q <= 0:
                    break
                orders.append({"side": side, "type": "market", "qty": q})
                n_orders += 1
                remaining -= q
                cur += q if side == "buy" else -q
            diff = target - cur
        elif self.idle >= 2 and diff == 0:
            # keep active: nudge position in signal direction, or toward flat if at limit
            if signal >= 0 and cur < self.max_pos:
                side = "buy"
            elif signal < 0 and cur > -self.max_pos:
                side = "sell"
            else:
                side = "sell" if cur > 0 else "buy"
            q = self._clip_qty(side, 2, cur)
            if q > 0:
                orders.append({"side": side, "type": "market", "qty": q})
                n_orders += 1
                cur += q if side == "buy" else -q
            diff = target - cur

        spread = best_ask - best_bid
        improve = spread > 1.5 * self.tick

        # passive leg toward target, skewed with the signal
        if diff != 0 and n_orders < self.max_orders:
            side = "buy" if diff > 0 else "sell"
            q = self._clip_qty(side, abs(diff), cur)
            if q > 0:
                if side == "buy":
                    px = best_bid + (self.tick if improve else 0.0)
                    px = min(px, best_ask - self.tick) if improve else px
                else:
                    px = best_ask - (self.tick if improve else 0.0)
                    px = max(px, best_bid + self.tick) if improve else px
                orders.append({"side": side, "type": "limit", "price": self._rp(px), "qty": q})
                n_orders += 1

        # small two-sided quotes, leaning with the imbalance
        if n_orders < self.max_orders - 1:
            lean_buy = signal > 0
            bid_px = best_bid if lean_buy else best_bid - self.tick
            ask_px = best_ask if not lean_buy else best_ask + self.tick
            bqty = self._clip_qty("buy", 3 if lean_buy else 1, cur)
            sqty = self._clip_qty("sell", 3 if not lean_buy else 1, cur)
            if bqty > 0 and bid_px > 0:
                orders.append({"side": "buy", "type": "limit", "price": self._rp(bid_px), "qty": bqty})
                n_orders += 1
            if sqty > 0 and n_orders < self.max_orders:
                orders.append({"side": "sell", "type": "limit", "price": self._rp(ask_px), "qty": sqty})
                n_orders += 1

        return orders
