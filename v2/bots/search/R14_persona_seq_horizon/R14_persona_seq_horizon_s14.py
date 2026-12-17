# Strategy: Herd-following retail margin punter that builds a slowly-smoothed "group chat" crowd-sentiment gauge from the breadth of buyer-initiated trades, resting bid-vs-ask depth, and price relative to its long-run "policy support" level; it goes heavily long (on margin, up to the limit) once the crowd turns bullish, buys more on dips expecting support to come, keeps tape-following with small trades in between, and only stampedes out (even flips into a small herd short) when sentiment turns persistently bearish or a margin-call-sized drawdown hits.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.ema_breadth = 0.0
        self.ema_book = 0.0
        self.ema_fast = None
        self.mode = 0          # 1 = group bull (margin long), 0 = waiting, -1 = panic herd short
        self.mode_steps = 0
        self.entry_price = None
        self.peak_price = None
        self.neg_count = 0
        self.just_panicked = False

    def _rnd(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        if mid is None or not (mid > 0) or math.isnan(mid):
            if tp:
                mid = float(tp[-1])
            else:
                return []
        mid = float(mid)
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]

        pos = int(obs.get("position", 0))

        # --- crowd breadth: how many in the "building" are buying ---
        breadth = 0.0
        if len(tv) > 0:
            v = np.asarray(tv, dtype=float)
            nb = float(np.sum(v > 0))
            ns = float(np.sum(v < 0))
            tot = nb + ns
            frac = (nb - ns) / tot if tot > 0 else 0.0
            av = float(np.sum(np.abs(v)))
            vw = float(np.sum(v)) / av if av > 0 else 0.0
            breadth = 0.6 * frac + 0.4 * vw
        self.ema_breadth += (breadth - self.ema_breadth) / 60.0

        # --- queue of people waiting to buy vs sell in the hall ---
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bd = float(sum(q for _, q in bids)) if bids else 0.0
        ad = float(sum(q for _, q in asks)) if asks else 0.0
        imb = (bd - ad) / (bd + ad) if (bd + ad) > 0 else 0.0
        self.ema_book += (imb - self.ema_book) / 40.0

        if self.ema_fast is None:
            self.ema_fast = mid
        self.ema_fast += (mid - self.ema_fast) / 15.0

        # --- "authorities support": price vs long-run level ---
        n = len(self.mids)
        z = 0.0
        if n >= 30:
            arr = np.asarray(self.mids[-200:])
            s = float(np.std(arr))
            z = (mid - float(np.mean(arr))) / (s + 1e-9)
            z = max(-5.0, min(5.0, z))
        sigma = 0.0
        if n >= 10:
            d = np.diff(np.asarray(self.mids[-100:]))
            sigma = float(np.std(d))
        if sigma <= 0:
            sigma = max(self.tick, mid * 0.0005)

        crowd = 0.5 * self.ema_breadth + 0.3 * self.ema_book + 0.2 * math.tanh(z / 2.0)

        # --- mode transitions ---
        self.mode_steps += 1
        self.just_panicked = False
        if self.mode == 1:
            self.peak_price = max(self.peak_price, mid) if self.peak_price else mid
            if crowd < -0.06:
                self.neg_count += 1
            else:
                self.neg_count = max(0, self.neg_count - 1)
            margin_call = (self.peak_price - mid) > 4.0 * sigma * math.sqrt(60.0) and crowd < 0.0
            sentiment_broke = self.neg_count >= 15 and self.mode_steps >= 50
            faded = self.mode_steps > 300 and crowd < 0.03
            if margin_call or sentiment_broke or faded:
                self.mode = -1 if (crowd < -0.12 and not faded) else 0
                self.mode_steps = 0
                self.neg_count = 0
                self.just_panicked = True
        elif self.mode == 0:
            if crowd > 0.10 and z > -0.5 and self.mode_steps >= 10:
                self.mode = 1
                self.mode_steps = 0
                self.entry_price = mid
                self.peak_price = mid
                self.neg_count = 0
            elif crowd < -0.15 and z < 0 and self.mode_steps >= 20:
                self.mode = -1
                self.mode_steps = 0
        else:  # panic short
            if self.mode_steps >= 50:
                if crowd > 0.10:
                    self.mode = 1
                    self.mode_steps = 0
                    self.entry_price = mid
                    self.peak_price = mid
                    self.neg_count = 0
                elif crowd > -0.03 or self.mode_steps > 300:
                    self.mode = 0
                    self.mode_steps = 0

        # --- target position ---
        dip = mid < self.ema_fast - 1.0 * sigma * math.sqrt(10.0)
        if self.mode == 1:
            excite = max(0.0, min(1.0, (crowd - 0.10) / 0.25))
            t = 40.0 + 45.0 * excite
            if dip:
                t += 15.0  # "support will come" - buy the dip on margin
        elif self.mode == 0:
            t = max(-10.0, min(10.0, 30.0 * crowd))
        else:
            sev = max(0.0, min(1.0, (-crowd - 0.15) / 0.25))
            t = -15.0 - 25.0 * sev
        t = int(round(max(-self.max_pos, min(self.max_pos, t))))

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        if best_ask is None or not (best_ask > 0) or math.isnan(best_ask):
            best_ask = mid
        if best_bid is None or not (best_bid > 0) or math.isnan(best_bid):
            best_bid = mid
        buy_px = self._rnd(best_ask + self.tick)
        sell_px = self._rnd(max(self.tick, best_bid - self.tick))

        orders = []
        diff = t - pos
        if abs(diff) >= 3:
            if self.just_panicked or (self.mode != 1 and pos > 0 and diff < 0 and abs(diff) > 20):
                qty = self.max_qty
            else:
                qty = min(self.max_qty, max(2, abs(diff) // 3))
            qty = min(qty, abs(diff))
            if diff > 0:
                orders.append({"side": "buy", "type": "limit", "price": buy_px, "qty": int(qty)})
            else:
                orders.append({"side": "sell", "type": "limit", "price": sell_px, "qty": int(qty)})
        else:
            # group-chat chatter: follow the latest tape with small trades around the target
            flow5 = float(np.sum(np.asarray(tv[-5:], dtype=float))) if len(tv) > 0 else 0.0
            side = None
            if self.mode == 1:
                if flow5 > 0 or mid < self.ema_fast:
                    side = "buy"
                elif flow5 < 0 and mid > self.ema_fast:
                    side = "sell"
            elif self.mode == -1:
                if flow5 < 0:
                    side = "sell"
                elif flow5 > 0 and mid < self.ema_fast:
                    side = "buy"
            else:
                if flow5 > 0:
                    side = "buy"
                elif flow5 < 0:
                    side = "sell"
            if side is None:
                side = "buy" if pos < t else "sell"
            q = 2 if abs(flow5) > 20 else 1
            if side == "buy":
                q = min(q, t + 5 - pos, self.max_pos - pos)
                if q > 0:
                    orders.append({"side": "buy", "type": "limit", "price": buy_px, "qty": int(q)})
            else:
                q = min(q, pos - (t - 5), pos + self.max_pos)
                if q > 0:
                    orders.append({"side": "sell", "type": "limit", "price": sell_px, "qty": int(q)})

        return orders[: self.max_orders]
