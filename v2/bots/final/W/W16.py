# Strategy: Liquidity-conditioned jump trader that z-scores each step's mid move against robust bipower volatility, rides large moves that happen while the book was deep and tight beforehand (informed repricing), fades large moves that happen right after the book had thinned or widened (liquidity-vacuum overshoot), and holds the resulting signal with a ~10-step exponential decay.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_mid = None
        self.prev_spread = None
        self.prev_depth = None
        self.ema_spread = None
        self.ema_depth = None
        self.rets = []
        self.S = 0.0
        self.last_pos = 0
        self.idle = 0
        self.decay = 0.92
        self.scale = 12.0

    def _round_px(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _clip_qty(self, q, side, pos):
        q = int(min(q, self.max_qty))
        if side == "buy":
            q = min(q, self.max_pos - pos)
        else:
            q = min(q, self.max_pos + pos)
        return max(q, 0)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        mid = float(obs.get("mid", 0.0) or 0.0)
        pos = int(obs.get("position", 0) or 0)
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        if not (mid > 0) or best_bid is None or best_ask is None:
            return []
        best_bid = float(best_bid)
        best_ask = float(best_ask)
        if not (math.isfinite(best_bid) and math.isfinite(best_ask)) or best_ask <= best_bid:
            return []

        spread = max(best_ask - best_bid, self.tick)
        bq = float(bids[0][1]) if len(bids) > 0 else 1.0
        aq = float(asks[0][1]) if len(asks) > 0 else 1.0
        depth = max(bq + aq, 1.0)

        # idle tracking
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        if self.ema_spread is None:
            self.ema_spread = spread
            self.ema_depth = depth

        # --- signal update ---
        if self.prev_mid is not None and self.prev_mid > 0:
            r = math.log(mid / self.prev_mid)
            self.rets.append(r)
            if len(self.rets) > 80:
                self.rets = self.rets[-80:]

            n = len(self.rets)
            if n >= 10:
                arr = np.abs(np.array(self.rets[-60:]))
                bp = math.sqrt(math.pi / 2.0 * float(np.mean(arr[1:] * arr[:-1])))
                sd = float(np.std(arr)) if n > 2 else 0.0
                sigma = bp if bp > 0 else sd
            else:
                sigma = 0.0
            floor = 0.5 * self.tick / mid
            sigma = max(sigma, floor, 1e-6)

            z = max(-8.0, min(8.0, r / sigma))
            mag = min(1.0, (abs(z) / 2.5) ** 2)

            # pre-move liquidity state relative to its own baseline
            ps = self.prev_spread if self.prev_spread else spread
            pd = self.prev_depth if self.prev_depth else depth
            L = math.log(max(ps, 1e-9) / max(self.ema_spread, 1e-9)) \
                - 0.5 * math.log(max(pd, 1e-9) / max(self.ema_depth, 1e-9))
            w = math.tanh(0.3 - 2.5 * L)  # >0 ride (liquid book), <0 fade (thin book)

            warm = 1.0 if n >= 20 else n / 20.0
            self.S = self.decay * self.S + warm * w * z * mag
        else:
            self.S *= self.decay

        # update liquidity baselines after using the pre-move values
        self.ema_spread = 0.98 * self.ema_spread + 0.02 * spread
        self.ema_depth = 0.98 * self.ema_depth + 0.02 * depth
        self.prev_mid = mid
        self.prev_spread = spread
        self.prev_depth = depth

        target = int(round(self.S * self.scale))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        orders = []

        def add(side, typ, qty, price=None):
            q = self._clip_qty(qty, side, pos)
            if q <= 0 or len(orders) >= self.max_orders:
                return
            o = {"side": side, "type": typ, "qty": q}
            if typ == "limit":
                o["price"] = self._round_px(price)
            orders.append(o)

        two_ticks = spread > 1.5 * self.tick
        buy_px = best_bid + self.tick if two_ticks else best_bid
        sell_px = best_ask - self.tick if two_ticks else best_ask

        if diff != 0:
            side = "buy" if diff > 0 else "sell"
            ad = abs(diff)
            if ad >= 15:
                mq = min(self.max_qty, ad)
                add(side, "market", mq)
                rem = ad - mq
                if rem > 0:
                    add(side, "limit", min(self.max_qty, rem),
                        buy_px if side == "buy" else sell_px)
            elif self.idle >= 2:
                add(side, "market", min(ad, 5))
            else:
                add(side, "limit", min(self.max_qty, ad),
                    buy_px if side == "buy" else sell_px)
        elif self.idle >= 2:
            # keep active: small nudge in the direction of the current signal
            if self.S > 0:
                side = "buy"
            elif self.S < 0:
                side = "sell"
            else:
                side = "sell" if pos > 0 else "buy"
            add(side, "market", 2)

        return orders
