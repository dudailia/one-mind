import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with an online-learned short-horizon
    fair value, selective taking, and a fast-move protection mode."""

    H = 5            # prediction horizon in steps
    MOVE_WIN = 10    # window for fast-move detection

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.soft_pos = int(0.6 * self.max_pos)
        self.hard_pos = int(0.75 * self.max_pos)

        self.n = 0
        self.mids = []
        self.var = (1.0 * self.tick) ** 2
        self.ema_slow = None
        self.avg_spread = None

        # Recursive least squares on normalised future returns
        self.theta = np.array([0.15, 0.10, 0.0, 0.0])
        self.P = np.eye(4) * 0.01
        self.pending = []
        self.err_model = 1.0
        self.err_zero = 1.0
        self.n_fit = 0

        self.stress_dir = 0
        self.stress_left = 0

    # ---------- helpers ----------
    @staticmethod
    def _num(x):
        try:
            v = float(x)
        except (TypeError, ValueError):
            return None
        return v if math.isfinite(v) else None

    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-6) * self.tick, 6)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-6) * self.tick, 6)

    def _limit(self, side, price, qty):
        return {"side": side, "type": "limit",
                "price": round(float(price), 2), "qty": int(qty)}

    def _update_vol(self, mid, spread):
        if self.mids:
            d = mid - self.mids[-1]
            cap = 5.0 * math.sqrt(self.var) + self.tick
            d = max(-cap, min(cap, d))
            a = 0.05 if self.n < 100 else 0.01
            self.var = (1 - a) * self.var + a * d * d
        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-100:]
        if self.ema_slow is None:
            self.ema_slow = mid
            self.avg_spread = spread
        else:
            self.ema_slow += 0.03 * (mid - self.ema_slow)
            self.avg_spread += 0.02 * (spread - self.avg_spread)

    def _features(self, obs, mid, vol):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        weights = (1.0, 0.5, 0.25)
        bq = sum(w * float(l[1]) for w, l in zip(weights, bids))
        aq = sum(w * float(l[1]) for w, l in zip(weights, asks))
        imb = (bq - aq) / (bq + aq) if bq + aq > 0 else 0.0

        vols = list(obs.get("trade_volumes") or [])[-12:]
        num = den = 0.0
        w = 1.0
        for v in reversed(vols):
            v = float(v)
            num += w * v
            den += w * abs(v)
            w *= 0.85
        flow = num / den if den > 0 else 0.0

        if len(self.mids) > self.H:
            mom = (mid - self.mids[-1 - self.H]) / (vol * math.sqrt(self.H))
        else:
            mom = 0.0
        dev = (mid - self.ema_slow) / (vol * 4.0)
        mom = max(-3.0, min(3.0, mom))
        dev = max(-3.0, min(3.0, dev))
        return np.array([imb, flow, mom, dev])

    def _learn(self, mid):
        while self.pending and self.n - self.pending[0][0] >= self.H:
            _, x, m0, scale = self.pending.pop(0)
            y = (mid - m0) / scale
            y = max(-4.0, min(4.0, y))
            pred = float(self.theta @ x)
            err = y - pred
            self.err_model = 0.995 * self.err_model + 0.005 * err * err
            self.err_zero = 0.995 * self.err_zero + 0.005 * y * y

            lam = 0.9995
            px = self.P @ x
            gain = px / (lam + float(x @ px))
            self.theta = self.theta + gain * err
            self.P = (self.P - np.outer(gain, px)) / lam
            self.P = 0.5 * (self.P + self.P.T)
            if float(np.trace(self.P)) > 1.0:
                self.P = np.eye(4) * 0.01
            self.n_fit += 1

    def _update_stress(self, mid, vol):
        if len(self.mids) > self.MOVE_WIN and self.n > 30:
            move = mid - self.mids[-1 - self.MOVE_WIN]
            threshold = max(4.0 * vol * math.sqrt(self.MOVE_WIN),
                            2.0 * self.avg_spread, 5.0 * self.tick)
            if abs(move) > threshold:
                self.stress_dir = 1 if move > 0 else -1
                self.stress_left = 8
                return
        if self.stress_left > 0:
            self.stress_left -= 1
            if self.stress_left == 0:
                self.stress_dir = 0

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list[dict]:
        try:
            return self._step(obs)
        except Exception:
            return []

    def _step(self, obs):
        bid = self._num(obs.get("best_bid"))
        ask = self._num(obs.get("best_ask"))
        if bid is None or ask is None or bid <= 0 or ask <= bid:
            return []

        tick = self.tick
        mid = 0.5 * (bid + ask)
        spread = ask - bid
        pos = int(obs.get("position", 0) or 0)

        self.n += 1
        vol_prev = max(math.sqrt(self.var), 0.25 * tick)
        self._update_vol(mid, spread)
        self._learn(mid)
        self._update_stress(mid, vol_prev)

        vol = max(math.sqrt(self.var), 0.25 * tick)
        x = self._features(obs, mid, vol)
        scale = vol * math.sqrt(self.H)
        self.pending.append((self.n, x, mid, scale))

        alpha = float(self.theta @ x) * scale
        cap = max(1.5 * spread, 2.0 * scale)
        alpha = max(-cap, min(cap, alpha))
        fair = mid + alpha

        # Short warm-up so volatility estimates are meaningful
        if self.n < 10:
            return []

        orders = []

        # 1) Fast move: cut losing inventory and stop leaning against it
        stress = self.stress_dir
        if stress != 0 and pos * stress < 0:
            left = min(abs(pos), 2 * self.max_qty)
            side = "buy" if pos < 0 else "sell"
            slip = max(2 * tick, vol)
            price = self._ceil(ask + slip) if side == "buy" \
                else self._floor(bid - slip)
            while left > 0:
                q = min(left, self.max_qty)
                orders.append(self._limit(side, price, q))
                left -= q
            return orders[:self.max_orders]

        # 2) Excess inventory: trim across the spread unless signal supports it
        if abs(pos) > self.hard_pos and pos * alpha <= 0:
            q = min(self.max_qty, abs(pos) - self.soft_pos)
            if pos > 0:
                orders.append(self._limit("sell", bid, q))
            else:
                orders.append(self._limit("buy", ask, q))
            return orders

        # 3) Reservation price with inventory skew
        inv = pos / float(self.max_pos)
        skew = inv * max(1.5 * spread, 2.0 * scale, 2.0 * tick)
        reservation = fair - skew

        # 4) Take liquidity only when the model has shown real skill
        skill = 1.0 - self.err_model / max(self.err_zero, 1e-9)
        took = 0
        if self.n_fit > 250 and skill > 0.02 and stress == 0:
            need = max(0.5 * tick, 0.25 * vol)
            if reservation - ask > need and pos < self.soft_pos:
                q = min(self.max_qty, self.soft_pos - pos)
                orders.append(self._limit("buy", ask, q))
                took = q
            elif bid - reservation > need and pos > -self.soft_pos:
                q = min(self.max_qty, self.soft_pos + pos)
                orders.append(self._limit("sell", bid, q))
                took = -q

        # 5) Passive quotes in layers
        edge = max(0.3 * tick, 0.2 * vol, 0.15 * spread)
        if stress != 0:
            edge += max(tick, vol)

        improve = tick if spread > 2.5 * tick else 0.0
        bid_px = self._floor(min(reservation - edge, bid + improve))
        ask_px = self._ceil(max(reservation + edge, ask - improve))
        if ask_px - bid_px < tick * 0.99:
            bid_px = self._floor(min(bid_px, bid))
            ask_px = self._ceil(max(ask_px, ask))

        step = max(tick, self._ceil(0.75 * vol))

        buy_room = max(0, self.soft_pos - pos - max(took, 0))
        sell_room = max(0, self.soft_pos + pos + min(took, 0))

        allow_buy = took >= 0
        allow_sell = took <= 0
        if stress < 0:
            # Falling fast: only buy to cover an existing short
            buy_room = min(buy_room, max(0, -pos))
        elif stress > 0:
            # Rising fast: only sell to reduce an existing long
            sell_room = min(sell_room, max(0, pos))

        for level in range(3):
            if allow_buy and buy_room > 0:
                q = min(self.max_qty, buy_room)
                p = self._floor(bid_px - level * step)
                if p > 0:
                    orders.append(self._limit("buy", p, q))
                    buy_room -= q
            if allow_sell and sell_room > 0:
                q = min(self.max_qty, sell_room)
                p = self._ceil(ask_px + level * step)
                orders.append(self._limit("sell", p, q))
                sell_room -= q

        return orders[:self.max_orders]
