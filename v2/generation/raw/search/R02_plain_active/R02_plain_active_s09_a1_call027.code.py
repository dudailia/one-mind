# Strategy: Adaptive market maker that quotes around an online-learned short-term fair value (microprice, book imbalance, trade flow, trend/reversion), skews quotes by inventory, takes liquidity when the predicted edge is large, and forces small trades so it never sits idle for more than two steps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.dec = max(0, int(round(-math.log10(self.tick))))

        self.last_pos = 0
        self.idle = 0
        self.mids = []
        self.ema_fast = None
        self.ema_slow = None
        self.vol = None

        # Online recursive least squares on normalized features
        self.nf = 6  # [micro, imb, flow, dev, trend, bias]
        self.w = np.array([0.6, 0.25, 0.35, -0.05, 0.0, 0.0])
        self.P = np.eye(self.nf) * 0.1
        self.lam = 0.997
        self.horizon = 3
        self.feat_hist = []  # (features, mid, scale)
        self.n_updates = 0

    # ------------------------------------------------------------------ helpers
    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, self.dec)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, self.dec)

    def _rnd(self, p):
        return round(round(p / self.tick) * self.tick, self.dec)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    # ------------------------------------------------------------------ core
    def _run(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0) or 0)

        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        def fnum(x):
            try:
                v = float(x)
                return v if math.isfinite(v) else None
            except Exception:
                return None

        best_bid = fnum(obs.get("best_bid"))
        best_ask = fnum(obs.get("best_ask"))
        if (best_bid is None or best_bid <= 0) and bids:
            best_bid = fnum(bids[0][0])
        if (best_ask is None or best_ask <= 0) and asks:
            best_ask = fnum(asks[0][0])
        mid = fnum(obs.get("mid"))

        if best_bid is None or best_bid <= 0 or best_ask is None or best_ask <= 0:
            if mid is None or mid <= 0:
                if self.mids:
                    mid = self.mids[-1]
                else:
                    return []
            if best_bid is None or best_bid <= 0:
                best_bid = self._floor(mid - tick)
            if best_ask is None or best_ask <= 0:
                best_ask = self._ceil(mid + tick)
        if best_ask <= best_bid:
            best_ask = best_bid + tick
        if mid is None or mid <= 0:
            mid = 0.5 * (best_bid + best_ask)
        spread = max(best_ask - best_bid, tick)
        s = max(spread, tick)

        # ---- state updates
        prev_mid = self.mids[-1] if self.mids else mid
        self.mids.append(mid)
        if len(self.mids) > 300:
            del self.mids[0]
        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
            self.vol = tick
        self.ema_fast += 0.2 * (mid - self.ema_fast)
        self.ema_slow += 0.02 * (mid - self.ema_slow)
        self.vol += 0.05 * (abs(mid - prev_mid) - self.vol)

        # ---- features
        wts = [1.0, 0.6, 0.4, 0.25, 0.15]
        bv = 0.0
        av = 0.0
        for i, lvl in enumerate(bids[:5]):
            q = fnum(lvl[1]) or 0.0
            bv += wts[i] * max(q, 0.0)
        for i, lvl in enumerate(asks[:5]):
            q = fnum(lvl[1]) or 0.0
            av += wts[i] * max(q, 0.0)
        imb = (bv - av) / (bv + av) if (bv + av) > 0 else 0.0

        bq = fnum(bids[0][1]) if bids else None
        aq = fnum(asks[0][1]) if asks else None
        if bq and aq and bq > 0 and aq > 0:
            micro = (best_bid * aq + best_ask * bq) / (aq + bq)
        else:
            micro = mid

        tv = obs.get("trade_volumes") or []
        tv = [fnum(v) or 0.0 for v in tv[-15:]]
        if tv:
            n = len(tv)
            rw = [0.85 ** (n - 1 - i) for i in range(n)]
            num = sum(r * v for r, v in zip(rw, tv))
            den = sum(r * abs(v) for r, v in zip(rw, tv))
            flow = num / den if den > 0 else 0.0
        else:
            flow = 0.0

        x = np.array([
            (micro - mid) / s,
            imb,
            flow,
            max(-5.0, min(5.0, (mid - self.ema_slow) / s)),
            max(-5.0, min(5.0, (self.ema_fast - self.ema_slow) / s)),
            1.0,
        ])

        # ---- RLS update using features from `horizon` steps ago
        self.feat_hist.append((x, mid, s))
        if len(self.feat_hist) > self.horizon:
            x0, m0, s0 = self.feat_hist.pop(0)
            y = max(-5.0, min(5.0, (mid - m0) / s0))
            Px = self.P.dot(x0)
            denom = self.lam + float(x0.dot(Px))
            if denom > 1e-12:
                k = Px / denom
                err = y - float(self.w.dot(x0))
                self.w = self.w + k * err
                self.P = (self.P - np.outer(k, Px)) / self.lam
                self.n_updates += 1
                if (not np.all(np.isfinite(self.P))) or np.trace(self.P) > 1e3:
                    self.P = np.eye(self.nf) * 0.1
                if not np.all(np.isfinite(self.w)):
                    self.w = np.array([0.6, 0.25, 0.35, -0.05, 0.0, 0.0])
                self.w = np.clip(self.w, -3.0, 3.0)

        pred = float(self.w.dot(x)) * s
        pred = max(-2.0 * s, min(2.0 * s, pred))
        fair = mid + pred

        # ---- inventory skew
        inv = pos / float(self.max_pos) if self.max_pos > 0 else 0.0
        skew = 1.5 * max(2 * tick, spread)
        res = fair - inv * skew

        # ---- price band (estimate of exchange reference)
        ref = sum(self.mids) / len(self.mids)
        tp = obs.get("trade_prices") or []
        if tp and len(self.mids) < 50:
            vals = [fnum(p) for p in tp if fnum(p)]
            if vals:
                ref = sum(vals) / len(vals)
        band_lo = ref * 0.952
        band_hi = ref * 1.048

        buy_cap = max(0, self.max_pos - pos)
        sell_cap = max(0, self.max_pos + pos)
        orders = []

        def add(side, qty, price=None, otype="limit"):
            nonlocal buy_cap, sell_cap
            if len(orders) >= self.max_orders:
                return 0
            qty = int(min(qty, self.max_qty, buy_cap if side == "buy" else sell_cap))
            if qty <= 0:
                return 0
            o = {"side": side, "type": otype, "qty": qty}
            if otype == "limit":
                p = price
                if side == "buy":
                    p = min(p, self._floor(band_hi))
                else:
                    p = max(p, self._ceil(band_lo))
                if p <= 0:
                    return 0
                o["price"] = float(round(p, self.dec))
            orders.append(o)
            if side == "buy":
                buy_cap -= qty
            else:
                sell_cap -= qty
            return qty

        # ---- aggressive taking when edge is large
        take_th = max(tick, 0.3 * spread)
        took_buy = took_sell = False
        if res - best_ask > take_th and buy_cap > 0:
            edge = (res - best_ask) / s
            q = int(min(self.max_qty, max(1, round(2 + 3 * edge)), aq if aq else self.max_qty))
            if add("buy", q, best_ask) > 0:
                took_buy = True
        elif best_bid - res > take_th and sell_cap > 0:
            edge = (best_bid - res) / s
            q = int(min(self.max_qty, max(1, round(2 + 3 * edge)), bq if bq else self.max_qty))
            if add("sell", q, best_bid) > 0:
                took_sell = True

        # ---- forced activity if idle
        force_side = None
        if self.idle >= 2 and not (took_buy or took_sell):
            if inv > 0.6:
                force_side = "sell"
            elif inv < -0.6:
                force_side = "buy"
            elif res > mid + 0.1 * tick:
                force_side = "buy"
            elif res < mid - 0.1 * tick:
                force_side = "sell"
            elif pos > 0:
                force_side = "sell"
            elif pos < 0:
                force_side = "buy"
            else:
                force_side = "buy" if np.random.rand() < 0.5 else "sell"
            if force_side == "buy" and buy_cap <= 0:
                force_side = "sell"
            if force_side == "sell" and sell_cap <= 0:
                force_side = "buy"
            fq = 2 if self.idle >= 3 else 1
            if self.idle >= 5:
                add(force_side, fq, otype="market")
            else:
                add(force_side, fq, best_ask if force_side == "buy" else best_bid)

        # ---- passive quotes
        h = max(0.5 * tick, 0.25 * spread, 0.5 * self.vol)
        improve = tick if spread >= 3 * tick - 1e-9 else 0.0

        bid_px = min(self._floor(res - h), self._rnd(best_bid + improve))
        bid_px = min(bid_px, self._rnd(best_ask - tick))
        ask_px = max(self._ceil(res + h), self._rnd(best_ask - improve))
        ask_px = max(ask_px, self._rnd(best_bid + tick))
        if ask_px <= bid_px:
            ask_px = self._rnd(bid_px + tick)

        base = 6.0
        bqty = int(round(base * (1.0 - inv)))
        sqty = int(round(base * (1.0 + inv)))
        bqty = max(1, min(self.max_qty, bqty))
        sqty = max(1, min(self.max_qty, sqty))

        if force_side != "sell" and not took_sell and buy_cap > 0:
            add("buy", bqty, bid_px)
            if buy_cap > 0 and inv < 0.5:
                add("buy", max(1, bqty // 2), self._rnd(bid_px - 2 * tick))
        if force_side != "buy" and not took_buy and sell_cap > 0:
            add("sell", sqty, ask_px)
            if sell_cap > 0 and inv > -0.5:
                add("sell", max(1, sqty // 2), self._rnd(ask_px + 2 * tick))

        return orders
