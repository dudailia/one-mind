# Strategy: Trades against aggressive order flow that gets absorbed without moving the price, i.e. it sides with the large hidden passive participant, adds a deep-book-versus-top-of-book divergence signal, and executes through an inventory-target engine that keeps it active.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.abs_ema = 0.0
        self.wall_ema = 0.0
        self.ref_ema = None
        self.last_pos = 0
        self.idle = 0
        self.flip = 1
        self.target_cap = int(0.85 * self.max_pos)

    # ---------- helpers ----------
    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _absorption(self, prices, vols):
        n = min(len(prices), len(vols))
        if n < 12:
            return 0.0
        p = np.asarray(prices[-n:], dtype=float)
        v = np.asarray(vols[-n:], dtype=float)
        w = min(20, n)
        gross = float(np.sum(np.abs(v[-w:])))
        if gross <= 0:
            return 0.0
        flow = float(np.sum(v[-w:])) / gross  # [-1, 1]
        diffs = np.diff(p)
        sd = float(np.std(diffs)) if diffs.size > 1 else 0.0
        scale = (sd + self.tick) * math.sqrt(w)
        move = (p[-1] - p[-w]) / scale
        s = 1.0 if flow > 0 else -1.0
        eff = max(-1.0, min(1.0, move * s))  # how far price followed the flow
        absorbed = flow * (1.0 - eff) * 0.5   # large when flow was NOT rewarded
        # side with the passive absorber: against the aggressors
        return -absorbed

    def _wall(self, bids, asks):
        if not bids or not asks:
            return 0.0
        tb = float(bids[0][1])
        ta = float(asks[0][1])
        top = (tb - ta) / (tb + ta) if (tb + ta) > 0 else 0.0
        db = sum(float(q) for _, q in bids[1:5])
        da = sum(float(q) for _, q in asks[1:5])
        deep = (db - da) / (db + da) if (db + da) > 0 else 0.0
        # follow the deep book when the visible top disagrees with it
        return deep - 0.5 * top

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        if mid <= 0:
            return []
        bb = obs.get("best_bid") or 0.0
        ba = obs.get("best_ask") or 0.0
        bb = float(bb) if bb and bb > 0 else mid - self.tick
        ba = float(ba) if ba and ba > 0 else mid + self.tick
        spread = ba - bb
        pos = int(obs.get("position", 0))
        prices = obs.get("trade_prices") or []
        vols = obs.get("trade_volumes") or []

        # activity bookkeeping
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # reference price estimate (exchange uses ~300-step trade average)
        last_px = float(prices[-1]) if prices else mid
        if self.ref_ema is None:
            self.ref_ema = last_px
        else:
            self.ref_ema += (last_px - self.ref_ema) / 150.0

        # signals
        a = self._absorption(prices, vols)
        w = self._wall(obs.get("bids") or [], obs.get("asks") or [])
        self.abs_ema = 0.6 * self.abs_ema + 0.4 * a
        self.wall_ema = 0.7 * self.wall_ema + 0.3 * w
        sig = 0.7 * self.abs_ema + 0.3 * self.wall_ema

        target = int(round(self.target_cap * math.tanh(2.5 * sig)))

        # band awareness: don't build into the edge of the price band
        dev = (mid - self.ref_ema) / self.ref_ema if self.ref_ema > 0 else 0.0
        if dev > 0.035 and target > 0:
            target = target // 3
        elif dev < -0.035 and target < 0:
            target = -((-target) // 3)

        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos
        orders = []

        def add(o):
            if len(orders) < self.max_orders and o["qty"] > 0:
                orders.append(o)

        side = "buy" if diff > 0 else "sell"
        ad = abs(diff)

        if ad >= 6:
            q = min(self.max_qty, ad)
            add({"side": side, "type": "market", "qty": int(q)})
            rem = ad - q
            if rem > 0:
                px = bb if side == "buy" else ba
                add({"side": side, "type": "limit", "price": self._round(px),
                     "qty": int(min(self.max_qty, rem))})
        elif ad >= 1:
            if self.idle >= 2:
                add({"side": side, "type": "market", "qty": int(ad)})
            else:
                if spread > 1.5 * self.tick:
                    px = bb + self.tick if side == "buy" else ba - self.tick
                else:
                    px = bb if side == "buy" else ba
                add({"side": side, "type": "limit", "price": self._round(px),
                     "qty": int(min(self.max_qty, ad))})
        else:
            # at target: keep active with small dither guided by the wall signal
            if self.idle >= 2:
                if abs(self.wall_ema) > 0.05:
                    d = 1 if self.wall_ema > 0 else -1
                else:
                    d = self.flip
                    self.flip = -self.flip
                if abs(pos + 2 * d) > self.max_pos:
                    d = -d
                add({"side": "buy" if d > 0 else "sell", "type": "market", "qty": 2})
            else:
                # passive two-level skewed quote, only on the signal side
                if sig > 0.02 and pos < self.max_pos:
                    add({"side": "buy", "type": "limit", "price": self._round(bb),
                         "qty": int(min(3, self.max_pos - pos))})
                elif sig < -0.02 and pos > -self.max_pos:
                    add({"side": "sell", "type": "limit", "price": self._round(ba),
                         "qty": int(min(3, self.max_pos + pos))})

        return orders
