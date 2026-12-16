# Strategy: Volatility regime switcher that market-makes and fades deviations from a slow EMA when realized volatility is low relative to its own history, and switches to aggressive momentum/order-flow trend following with market orders when realized volatility is high, with hysteresis between regimes and an idle guard to keep trading.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.mids = []
        self.rv_hist = []
        self.ema_fast = None
        self.ema_slow = None
        self.ema_fair = None
        self.regime = "low"
        self.last_pos = 0
        self.idle = 0
        self.alt = 1
        self.hi_enter = 1.35
        self.hi_exit = 1.05

    # ---------- helpers ----------
    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _ema(self, prev, x, n):
        if prev is None:
            return x
        a = 2.0 / (n + 1.0)
        return prev + a * (x - prev)

    def _add(self, orders, side, otype, qty, pos, pend, price=None):
        if len(orders) >= self.max_orders:
            return 0
        qty = int(min(qty, self.max_qty))
        if side == "buy":
            room = self.max_pos - (pos + pend["buy"])
        else:
            room = self.max_pos + (pos - pend["sell"])
        qty = int(min(qty, room))
        if qty <= 0:
            return 0
        o = {"side": side, "type": otype, "qty": qty}
        if otype == "limit":
            o["price"] = self._rp(price)
        orders.append(o)
        pend[side] += qty
        return qty

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0))
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        mid = obs.get("mid")
        tp = obs.get("trade_prices") or []
        if mid is None or not math.isfinite(mid) or mid <= 0:
            if tp:
                mid = float(tp[-1])
            elif self.mids:
                mid = self.mids[-1]
            else:
                return []
        mid = float(mid)

        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        if best_bid is None or not math.isfinite(best_bid) or best_bid <= 0:
            best_bid = mid - tick
        if best_ask is None or not math.isfinite(best_ask) or best_ask <= 0:
            best_ask = mid + tick
        if best_ask <= best_bid:
            best_bid, best_ask = mid - tick, mid + tick
        spread = best_ask - best_bid

        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-400:]

        self.ema_fast = self._ema(self.ema_fast, mid, 8)
        self.ema_slow = self._ema(self.ema_slow, mid, 30)
        self.ema_fair = self._ema(self.ema_fair, mid, 40)

        arr = np.asarray(self.mids, dtype=float)
        n = len(arr)

        # ----- realized volatility & regime -----
        short_vol = 0.0
        if n >= 4:
            r = np.diff(np.log(arr[-21:]))
            short_vol = float(np.std(r))
            self.rv_hist.append(short_vol)
            if len(self.rv_hist) > 300:
                self.rv_hist = self.rv_hist[-300:]
        if len(self.rv_hist) >= 30:
            baseline = float(np.median(self.rv_hist))
        elif n >= 4:
            baseline = float(np.std(np.diff(np.log(arr))))
        else:
            baseline = 0.0
        ratio = short_vol / baseline if baseline > 1e-12 else 1.0

        if n >= 25:
            if self.regime == "low" and ratio > self.hi_enter:
                self.regime = "high"
            elif self.regime == "high" and ratio < self.hi_exit:
                self.regime = "low"

        # order flow imbalance
        tv = obs.get("trade_volumes") or []
        tv_recent = tv[-20:]
        tot = sum(abs(v) for v in tv_recent)
        flow = (sum(tv_recent) / tot) if tot > 0 else 0.0

        orders = []
        pend = {"buy": 0, "sell": 0}
        market_sent = False

        if self.regime == "low":
            # ---- mean reversion + market making ----
            if n >= 10:
                sd = float(np.std(arr[-30:]))
                sd = max(sd, tick)
                z = (mid - self.ema_fair) / sd
            else:
                z = 0.0
            target = int(max(-90, min(90, round(-z * 35 - flow * 10))))
            gap = target - pos

            if spread >= 3 * tick - 1e-9:
                bid_px = best_bid + tick
                ask_px = best_ask - tick
            else:
                bid_px = best_bid
                ask_px = best_ask
            if bid_px >= ask_px:
                bid_px, ask_px = best_bid, best_ask

            buy_q = int(max(1, min(self.max_qty, round(5 + gap / 8.0))))
            sell_q = int(max(1, min(self.max_qty, round(5 - gap / 8.0))))

            if gap > 25:
                if self._add(orders, "buy", "market", 5, pos, pend) > 0:
                    market_sent = True
            elif gap < -25:
                if self._add(orders, "sell", "market", 5, pos, pend) > 0:
                    market_sent = True

            self._add(orders, "buy", "limit", buy_q, pos, pend, bid_px)
            self._add(orders, "sell", "limit", sell_q, pos, pend, ask_px)
            # second layer one tick deeper
            self._add(orders, "buy", "limit", max(1, buy_q // 2), pos, pend, bid_px - tick)
            self._add(orders, "sell", "limit", max(1, sell_q // 2), pos, pend, ask_px + tick)
        else:
            # ---- momentum / trend following ----
            denom = max(short_vol * mid * 3.0, tick)
            mom = (self.ema_fast - self.ema_slow) / denom
            sig = 0.7 * math.tanh(mom * 0.8) + 0.3 * flow
            target = int(max(-self.max_pos, min(self.max_pos, round(sig * self.max_pos))))
            gap = target - pos

            if abs(gap) >= 3:
                side = "buy" if gap > 0 else "sell"
                remaining = min(abs(gap), 2 * self.max_qty)
                while remaining > 0 and len(orders) < self.max_orders:
                    q = self._add(orders, side, "market", min(remaining, self.max_qty), pos, pend)
                    if q <= 0:
                        break
                    market_sent = True
                    remaining -= q
                # passive add on the trend side at the touch
                if side == "buy":
                    self._add(orders, "buy", "limit", 4, pos, pend, best_bid)
                else:
                    self._add(orders, "sell", "limit", 4, pos, pend, best_ask)
            else:
                # near target: light two-sided quoting, wider in high vol
                self._add(orders, "buy", "limit", 2, pos, pend, best_bid - tick)
                self._add(orders, "sell", "limit", 2, pos, pend, best_ask + tick)

        # ---- idle guard: keep position changing ----
        if self.idle >= 2 and not market_sent:
            if gap != 0:
                d = 1 if gap > 0 else -1
            elif pos != 0:
                d = -1 if pos > 0 else 1
            else:
                d = self.alt
                self.alt = -self.alt
            q = 2
            if d > 0 and pos + pend["buy"] + q > self.max_pos:
                d = -1
            elif d < 0 and pos - pend["sell"] - q < -self.max_pos:
                d = 1
            side = "buy" if d > 0 else "sell"
            if len(orders) >= self.max_orders:
                orders.pop()
            self._add(orders, side, "market", q, pos, pend)

        return orders
