# Strategy: Slow anchor-reversion trader that estimates the exchange's ~300-step reference price from trade prints, z-scores the mid's deviation from that anchor using long-horizon volatility, and holds a contrarian inventory that fades multi-hundred-step drifts back toward the anchor (stronger as price approaches the 5% band edge).
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.n = 0
        self.anchor = None          # slow estimate of reference price
        self.prev_mid = None
        self.var = None             # long-horizon per-step variance of mid
        self.prev_trades = []
        self.last_pos = 0
        self.idle = 0
        self.horizon = 150.0
        self.anchor_span = 300.0

    def _new_trades(self, prices, vols):
        # identify newly printed trades by matching overlap with previous tail
        old = self.prev_trades
        cur = list(zip(prices, vols))
        if not old:
            return cur
        m = len(old)
        best = 0
        for k in range(min(m, len(cur)), 0, -1):
            if old[m - k:] == cur[:k]:
                best = k
                break
        return cur[best:]

    def on_tick(self, obs: dict) -> list:
        mid = float(obs.get("mid", 0.0) or 0.0)
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0))
        prices = list(obs.get("trade_prices", []) or [])
        vols = list(obs.get("trade_volumes", []) or [])
        if not (mid > 0) or mid != mid:
            return []
        try:
            bb = float(bb)
            ba = float(ba)
        except Exception:
            bb, ba = mid - self.tick, mid + self.tick
        if not (bb > 0) or bb != bb:
            bb = mid - self.tick
        if not (ba > 0) or ba != ba:
            ba = mid + self.tick
        if ba <= bb:
            ba = bb + self.tick

        self.n += 1

        # --- update anchor from new trade prints (volume weighted), fallback to mid
        new = self._new_trades(prices, vols)
        self.prev_trades = list(zip(prices, vols))[-50:]
        if new:
            w = sum(abs(v) for _, v in new)
            if w > 0:
                px = sum(p * abs(v) for p, v in new) / w
            else:
                px = sum(p for p, _ in new) / len(new)
        else:
            px = mid
        if self.anchor is None:
            self.anchor = px
        else:
            alpha = max(1.0 / (self.n + 1.0), 1.0 / self.anchor_span)
            self.anchor += alpha * (px - self.anchor)

        # --- long-horizon volatility
        if self.prev_mid is not None:
            d = mid - self.prev_mid
            a = max(1.0 / (self.n + 1.0), 1.0 / 400.0)
            if self.var is None:
                self.var = d * d
            else:
                self.var += a * (d * d - self.var)
        self.prev_mid = mid
        sig = math.sqrt(self.var) if self.var else 0.0
        sig = max(sig, 0.5 * self.tick)
        scale = sig * math.sqrt(self.horizon)

        # --- contrarian target vs anchor
        dev = mid - self.anchor
        z = dev / (scale + 1e-12)
        # band-edge pressure: deviation as fraction of 5% band
        band_frac = dev / (0.05 * self.anchor + 1e-12)
        raw = math.tanh(z / 1.5) + 0.6 * max(-1.0, min(1.0, band_frac))
        warm = min(1.0, self.n / 60.0)
        target = -0.85 * self.max_pos * max(-1.0, min(1.0, raw)) * (0.3 + 0.7 * warm)
        tgt = int(round(target))
        tgt = max(-self.max_pos, min(self.max_pos, tgt))

        # --- activity tracking
        if pos == self.last_pos:
            self.idle += 1
        else:
            self.idle = 0
        self.last_pos = pos

        orders = []
        diff = tgt - pos
        if diff == 0 and self.idle >= 2:
            # small lean in the contrarian direction to stay active
            lean = -1 if z > 0 else 1
            if abs(pos + lean) <= self.max_pos:
                diff = lean
            else:
                diff = -lean

        if diff != 0:
            qty = min(self.max_qty, abs(diff))
            if diff > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(ba + self.tick, 2), "qty": int(qty)})
            else:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(bb - self.tick, 2), "qty": int(qty)})

        # --- passive add-on quote in the target direction when spread is wide
        spread = ba - bb
        rem = abs(tgt - pos) - min(self.max_qty, abs(tgt - pos))
        if spread > 1.5 * self.tick and len(orders) < self.max_orders:
            pq = int(min(3, max(1, rem)))
            if tgt > pos or (tgt == pos and z < 0):
                if pos + (orders[0]["qty"] if orders and orders[0]["side"] == "buy" else 0) + pq <= self.max_pos:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": round(bb + self.tick, 2), "qty": pq})
            else:
                if pos - (orders[0]["qty"] if orders and orders[0]["side"] == "sell" else 0) - pq >= -self.max_pos:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": round(ba - self.tick, 2), "qty": pq})

        return orders
