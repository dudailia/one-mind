import math
import numpy as np


class Strategy:
    """Inventory-aware market maker with a shock (flash crash / spike) regime.

    Normal regime: quote both sides around a predicted fair value, skewed by inventory.
    Shock regime:  stop leaning against the move, cut exposure, then trade the
                   partial reversion only once the move has stalled.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.soft_pos = int(0.6 * self.max_pos)
        self.revert_pos = int(0.5 * self.max_pos)

        self.mids = []
        self.n = 0
        self.var_fast = (0.7 * self.tick) ** 2
        self.var_slow = (0.7 * self.tick) ** 2
        self.avg_spread = None

        # Online ridge regression for short-horizon mid changes
        self.horizon = 5
        self.k = 3
        self.A = np.zeros((self.k, self.k))
        self.b = np.zeros(self.k)
        self.feats = []
        self.samples = 0

        # Shock state
        self.shock = 0
        self.anchor = 0.0
        self.extreme = 0.0
        self.since_extreme = 0
        self.shock_age = 0
        self.attempts = 0
        self.reverting = False
        self.cooldown = 0

    # ---------- helpers ----------

    def _down(self, p):
        return round(math.floor(p / self.tick + 1e-6) * self.tick, 6)

    def _up(self, p):
        return round(math.ceil(p / self.tick - 1e-6) * self.tick, 6)

    def _limit(self, side, price, qty):
        return {"side": side, "type": "limit",
                "price": round(float(price), 6), "qty": int(qty)}

    def _slices(self, side, price, total, max_slices):
        out = []
        total = int(total)
        while total > 0 and len(out) < max_slices:
            q = min(self.max_qty, total)
            out.append(self._limit(side, price, q))
            total -= q
        return out

    # ---------- main entry ----------

    def on_tick(self, obs: dict) -> list:
        try:
            orders = self._step(obs)
        except Exception:
            return []
        good = [o for o in orders if o["qty"] > 0 and o.get("price", 1.0) > 0]
        return good[: self.max_orders]

    def _step(self, obs):
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        mid = obs.get("mid")
        if bid is None or ask is None or mid is None:
            return []
        bid, ask, mid = float(bid), float(ask), float(mid)
        if not (math.isfinite(bid) and math.isfinite(ask) and math.isfinite(mid)):
            return []
        if bid <= 0 or ask <= bid:
            return []

        pos = int(obs.get("position", 0))
        spread = ask - bid

        self._update_stats(mid, spread)
        x, micro = self._features(obs, bid, ask, mid)
        pred = self._learn_and_predict(x, mid, spread)
        self._update_shock(mid)

        if self.n < 20:
            return []
        if self.shock != 0:
            return self._shock_orders(bid, ask, mid, spread, pos)
        return self._maker_orders(bid, ask, spread, pos, micro, pred)

    # ---------- statistics and signals ----------

    def _update_stats(self, mid, spread):
        if self.mids:
            d = mid - self.mids[-1]
            self.var_fast += 0.10 * (d * d - self.var_fast)
            # Winsorised so that a shock does not inflate the baseline
            cap = 3.0 * math.sqrt(self.var_slow)
            dc = max(-cap, min(cap, d))
            alpha = 0.05 if self.n < 60 else 0.01
            self.var_slow += alpha * (dc * dc - self.var_slow)
            self.var_slow = max(self.var_slow, (0.3 * self.tick) ** 2)
        if self.avg_spread is None:
            self.avg_spread = spread
        else:
            s = min(spread, 3.0 * self.avg_spread)
            self.avg_spread += 0.02 * (s - self.avg_spread)
        self.mids.append(mid)
        if len(self.mids) > 400:
            del self.mids[:100]
        self.n += 1

    def _features(self, obs, bid, ask, mid):
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        qb = float(sum(l[1] for l in bids[:3]))
        qa = float(sum(l[1] for l in asks[:3]))
        imb = (qb - qa) / (qb + qa) if qb + qa > 0 else 0.0

        vols = obs.get("trade_volumes")
        vols = list(vols)[-20:] if vols is not None else []
        tot = float(sum(abs(v) for v in vols))
        flow = float(sum(vols)) / tot if tot > 0 else 0.0

        ret = 0.0
        if len(self.mids) > 5:
            scale = 3.0 * math.sqrt(self.var_slow * 5.0)
            ret = (mid - self.mids[-6]) / scale
            ret = max(-1.0, min(1.0, ret))

        b1 = float(bids[0][1]) if bids else 1.0
        a1 = float(asks[0][1]) if asks else 1.0
        micro = mid
        if a1 + b1 > 0:
            raw = (bid * a1 + ask * b1) / (a1 + b1)
            micro = mid + 0.4 * (raw - mid)
        return np.array([imb, flow, ret]), micro

    def _learn_and_predict(self, x, mid, spread):
        self.feats.append((x, mid))
        if len(self.feats) > self.horizon:
            x0, m0 = self.feats.pop(0)
            if self.shock == 0:
                cap = 4.0 * math.sqrt(self.var_slow * self.horizon)
                y = max(-cap, min(cap, mid - m0))
                self.A = 0.998 * self.A + np.outer(x0, x0)
                self.b = 0.998 * self.b + x0 * y
                self.samples += 1
        if self.samples < 80:
            return 0.0
        beta = np.linalg.solve(self.A + 20.0 * np.eye(self.k), self.b)
        pred = float(np.dot(beta, x))
        if not math.isfinite(pred):
            return 0.0
        lim = max(self.tick, spread)
        return max(-lim, min(lim, pred))

    # ---------- shock detection ----------

    def _update_shock(self, mid):
        if self.cooldown > 0:
            self.cooldown -= 1

        if self.shock == 0:
            look = 20
            if self.n < 40 or len(self.mids) <= look or self.cooldown > 0:
                return
            move = mid - self.mids[-1 - look]
            z = move / math.sqrt(self.var_slow * look)
            min_move = max(8.0 * self.tick, 3.0 * self.avg_spread)
            if abs(z) > 4.0 and abs(move) >= min_move:
                self.shock = 1 if move > 0 else -1
                ref = self.mids[-60:-look]
                self.anchor = float(np.median(ref)) if ref else self.mids[-1 - look]
                self.extreme = mid
                self.since_extreme = 0
                self.shock_age = 0
                self.attempts = 0
                self.reverting = False
            return

        self.shock_age += 1
        if (mid - self.extreme) * self.shock > 0:
            self.extreme = mid
            self.since_extreme = 0
            self.reverting = False
        else:
            self.since_extreme += 1

        disp = abs(self.extreme - self.anchor)
        retr = abs(mid - self.extreme) / disp if disp > 0 else 1.0

        if (not self.reverting and self.attempts < 3
                and self.since_extreme >= 8 and 0.12 <= retr < 0.5):
            self.reverting = True
            self.attempts += 1

        finished = retr >= 0.65 and self.since_extreme >= 5
        stalled = self.since_extreme >= 150
        if finished or stalled or self.shock_age > 500:
            self.shock = 0
            self.reverting = False
            self.cooldown = 30

    # ---------- shock regime orders ----------

    def _shock_orders(self, bid, ask, mid, spread, pos):
        d = self.shock
        wide = spread > 2.5 * self.tick
        in_bid = bid + self.tick if wide else bid
        in_ask = ask - self.tick if wide else ask

        if not self.reverting:
            # The move is still live: never add against it, reduce exposure to it.
            if pos * d < 0:
                side = "sell" if pos > 0 else "buy"
                affordable = spread <= 4.0 * max(self.avg_spread, self.tick)
                if self.since_extreme <= 3 and affordable:
                    price = bid if side == "sell" else ask
                else:
                    price = in_ask if side == "sell" else in_bid
                return self._slices(side, price, abs(pos), 5)
            if pos * d > 0 and self.since_extreme >= 3:
                # Position gained from the move: take profit passively.
                side = "sell" if pos > 0 else "buy"
                price = in_ask if side == "sell" else in_bid
                return self._slices(side, price, abs(pos), 3)
            return []

        # Move has stalled and started to retrace: build a reversion position.
        disp = abs(self.extreme - self.anchor)
        retr = abs(mid - self.extreme) / disp if disp > 0 else 1.0
        orders = []
        want = -d * self.revert_pos
        gap = want - pos
        if retr < 0.4 and gap * d < 0:
            side = "buy" if gap > 0 else "sell"
            price = in_bid if side == "buy" else in_ask
            orders += self._slices(side, price, abs(gap), 3)

        # Resting profit target
        if pos * d < 0:
            target = self.extreme + 0.6 * (self.anchor - self.extreme)
            if pos > 0:
                price = max(self._up(target), in_ask)
                orders += self._slices("sell", price, pos, 5)
            else:
                price = min(self._down(target), in_bid)
                orders += self._slices("buy", price, -pos, 5)
        return orders

    # ---------- normal regime orders ----------

    def _maker_orders(self, bid, ask, spread, pos, micro, pred):
        t = self.tick
        sig = math.sqrt(max(self.var_fast, self.var_slow))
        fair = micro + pred
        inv = pos / float(self.max_pos)
        res = fair - inv * (spread + 4.0 * sig)
        edge = max(0.5 * t, 0.3 * spread + 0.3 * sig)

        orders = []

        # Cross the spread only to cut inventory when the forecast is clearly adverse
        if pos > 20 and fair < bid - 0.25 * spread:
            orders.append(self._limit("sell", bid, min(self.max_qty, pos)))
            pos_after = pos - self.max_qty
        elif pos < -20 and fair > ask + 0.25 * spread:
            orders.append(self._limit("buy", ask, min(self.max_qty, -pos)))
            pos_after = pos + self.max_qty
        else:
            pos_after = pos
        crossed = len(orders) > 0

        wide = spread > 2.5 * t
        top_bid = bid + t if wide else bid
        top_ask = ask - t if wide else ask
        my_bid = min(self._down(res - edge), top_bid)
        my_ask = max(self._up(res + edge), top_ask)
        if my_ask - my_bid < t * 0.5:
            my_bid, my_ask = bid, ask

        buy_room = max(0, self.soft_pos - pos_after)
        sell_room = max(0, self.soft_pos + pos_after)

        # Avoid quoting the adding side while short-term volatility is elevated
        stressed = self.var_fast > 9.0 * self.var_slow
        if stressed:
            buy_room = max(0, -pos_after)
            sell_room = max(0, pos_after)
        if crossed:
            if pos > 0:
                buy_room = 0
            else:
                sell_room = 0

        step = max(1, int(round(sig / t))) * t
        for lvl in range(3):
            if buy_room > 0:
                q = min(self.max_qty, buy_room)
                orders.append(self._limit("buy", my_bid - lvl * step, q))
                buy_room -= q
            if sell_room > 0:
                q = min(self.max_qty, sell_room)
                orders.append(self._limit("sell", my_ask + lvl * step, q))
                sell_room -= q
        return orders
