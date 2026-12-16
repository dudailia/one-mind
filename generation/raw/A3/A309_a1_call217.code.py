import math
import numpy as np


class Strategy:
    """
    Self-calibrating microstructure market maker.

    Instead of committing to a fixed rule (momentum, mean reversion, and so on),
    the strategy builds seven microstructure features each step:
      - L1 imbalance
      - decayed depth imbalance
      - book sparsity asymmetry
      - multi-step order-flow pressure
      - short signed flow
      - absorption residual (price response left over after removing an
        online-estimated Kyle-lambda impact)
      - displacement from trade VWAP

    It learns their link to the mid move a few steps ahead with recursive
    least squares and a forgetting factor. Its out-of-sample skill is measured
    against a zero forecast and used as a confidence gate. The learned alpha
    shifts a skewed, laddered passive quote. It crosses the spread only when the
    forecast edge clearly beats the cost of crossing.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        try:
            self.nd = max(0, int(round(-math.log10(self.tick)))) + 0
        except Exception:
            self.nd = 2

        self.nf = 7
        self.H = 4
        self.lam = 0.997
        self.w = np.zeros(self.nf)
        self.P = np.eye(self.nf) * 0.5
        self.fmean = np.zeros(self.nf)
        self.fvar = np.ones(self.nf)
        self.fn = 0
        self.hist = []
        self.mse_m = 1e-12
        self.mse_0 = 1e-12
        self.nupd = 0

        self.vol = None
        self.spr = None
        self.prev_mid = None
        self.prev_bb = None
        self.prev_ba = None
        self.prev_bq = None
        self.prev_aq = None
        self.ofi_ema = 0.0
        self.cov_ps = 0.0
        self.var_s = 1e-6

    # ------------------------------------------------------------------ utils
    def _fin(self, x):
        try:
            x = float(x)
            return x if math.isfinite(x) else None
        except Exception:
            return None

    def _rp(self, px):
        return round(round(px / self.tick) * self.tick, self.nd)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    # ------------------------------------------------------------------- core
    def _run(self, obs):
        tick = self.tick
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        bb = self._fin(obs.get("best_bid"))
        ba = self._fin(obs.get("best_ask"))
        mid = self._fin(obs.get("mid"))
        if bb is None and bids:
            bb = self._fin(bids[0][0])
        if ba is None and asks:
            ba = self._fin(asks[0][0])
        if mid is None:
            if bb is not None and ba is not None:
                mid = 0.5 * (bb + ba)
            else:
                return []
        if bb is None:
            bb = mid - tick
        if ba is None:
            ba = mid + tick
        if ba <= bb:
            ba = bb + tick
        spread = ba - bb
        pos = int(obs.get("position", 0) or 0)

        # volatility and spread trackers
        if self.prev_mid is not None:
            d = abs(mid - self.prev_mid)
            self.vol = d if self.vol is None else 0.97 * self.vol + 0.03 * d
        if self.vol is None:
            self.vol = tick
        vol = max(self.vol, 0.5 * tick)
        self.spr = spread if self.spr is None else 0.95 * self.spr + 0.05 * spread

        # ------------------------------------------------------------ features
        bq = [max(0.0, float(q)) for p, q in bids]
        aq = [max(0.0, float(q)) for p, q in asks]
        bq0 = bq[0] if bq else 0.0
        aq0 = aq[0] if aq else 0.0

        f = np.zeros(self.nf)
        f[0] = (bq0 - aq0) / (bq0 + aq0) if (bq0 + aq0) > 0 else 0.0

        wts = [1.0, 0.7, 0.5, 0.35, 0.25]
        sb = sum(wts[i] * bq[i] for i in range(min(5, len(bq))))
        sa = sum(wts[i] * aq[i] for i in range(min(5, len(aq))))
        f[1] = (sb - sa) / (sb + sa) if (sb + sa) > 0 else 0.0

        # book sparsity asymmetry: a sparse ask side lets price lift more easily
        if len(bids) >= 2 and len(asks) >= 2:
            ga = float(asks[-1][0]) - ba
            gb = bb - float(bids[-1][0])
            f[2] = (ga - gb) / (ga + gb + tick)
        # order-flow pressure at the touch
        if self.prev_bb is not None:
            e = 0.0
            if bb >= self.prev_bb:
                e += bq0
            if bb <= self.prev_bb:
                e -= self.prev_bq
            if ba <= self.prev_ba:
                e -= aq0
            if ba >= self.prev_ba:
                e += self.prev_aq
            self.ofi_ema = 0.7 * self.ofi_ema + 0.3 * e
        f[3] = self.ofi_ema

        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        n = min(len(tp), len(tv))
        if n > 0:
            tp = [float(x) for x in tp[-n:]]
            tv = [float(x) for x in tv[-n:]]
            f[4] = sum(tv[-10:])
            W = min(30, n)
            S = sum(tv[-W:])
            dP = tp[-1] - tp[-W]
            self.cov_ps = 0.98 * self.cov_ps + 0.02 * dP * S
            self.var_s = 0.98 * self.var_s + 0.02 * S * S
            lamk = self.cov_ps / (self.var_s + 1e-9)
            f[5] = (dP - lamk * S) / vol
            av = sum(abs(v) for v in tv)
            if av > 0:
                vwap = sum(p * abs(v) for p, v in zip(tp, tv)) / av
                f[6] = (mid - vwap) / vol

        # online standardisation
        self.fn += 1
        a = max(0.01, 1.0 / self.fn)
        dlt = f - self.fmean
        self.fmean += a * dlt
        self.fvar = (1 - a) * self.fvar + a * dlt * dlt
        z = np.clip((f - self.fmean) / np.sqrt(self.fvar + 1e-12), -4.0, 4.0)

        # --------------------------------------------- learning (RLS, horizon H)
        pred_raw = float(self.w @ z)
        cap = 2.0 * spread + 3.0 * vol
        pred_raw = max(-cap, min(cap, pred_raw))
        self.hist.append((mid, z, pred_raw))
        if len(self.hist) > self.H:
            m0, x, p0 = self.hist.pop(0)
            y = mid - m0
            yc = 5.0 * vol * math.sqrt(self.H)
            y = max(-yc, min(yc, y))
            self.mse_m = 0.99 * self.mse_m + 0.01 * (y - p0) ** 2
            self.mse_0 = 0.99 * self.mse_0 + 0.01 * y * y
            self.nupd += 1
            Px = self.P @ x
            den = self.lam + float(x @ Px)
            if den > 1e-12:
                k = Px / den
                self.w = self.w + k * (y - float(self.w @ x))
                self.P = (self.P - np.outer(k, Px)) / self.lam
            if (not np.all(np.isfinite(self.P))) or np.trace(self.P) > 1e4 \
                    or not np.all(np.isfinite(self.w)):
                self.P = np.eye(self.nf) * 0.5
                self.w = np.zeros(self.nf)

        skill = 0.0
        if self.nupd >= 150 and self.mse_0 > 0:
            skill = 1.0 - self.mse_m / self.mse_0
        conf = max(0.0, min(1.0, skill * 5.0))
        alpha = pred_raw * conf
        fair = mid + alpha

        # ------------------------------------------------------------- quoting
        inv = pos / float(self.max_pos)
        skew = inv * (0.5 * spread + 2.0 * vol) * 1.5
        r = fair - skew
        half = max(0.45 * spread, 0.5 * tick, 0.5 * vol)

        bid_px = math.floor((r - half) / tick + 1e-9) * tick
        ask_px = math.ceil((r + half) / tick - 1e-9) * tick
        if spread > 1.5 * tick:
            bid_px = min(bid_px, bb + tick)
            ask_px = max(ask_px, ba - tick)
        else:
            bid_px = min(bid_px, bb)
            ask_px = max(ask_px, ba)
        bid_px = min(bid_px, ba - tick)
        ask_px = max(ask_px, bb + tick)

        orders = []
        buy_room = self.max_pos - pos
        sell_room = self.max_pos + pos

        # aggressive take when edge clearly beats crossing cost
        thr = 0.5 * spread + 0.5 * vol + tick
        took_buy = took_sell = False
        if conf > 0.3:
            if fair - ba > thr and pos < 0.6 * self.max_pos and buy_room > 0:
                q = int(min(self.max_qty, buy_room, max(1, round(self.max_qty * conf))))
                if q > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._rp(ba), "qty": q})
                    buy_room -= q
                    took_buy = True
            elif bb - fair > thr and pos > -0.6 * self.max_pos and sell_room > 0:
                q = int(min(self.max_qty, sell_room, max(1, round(self.max_qty * conf))))
                if q > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._rp(bb), "qty": q})
                    sell_room -= q
                    took_sell = True

        # emergency de-risk when near limit and alpha is not supportive
        if not (took_buy or took_sell):
            if pos > 0.9 * self.max_pos and alpha <= 0.25 * vol:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._rp(bb), "qty": int(min(self.max_qty, pos))})
                took_sell = True
            elif pos < -0.9 * self.max_pos and alpha >= -0.25 * vol:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._rp(ba), "qty": int(min(self.max_qty, -pos))})
                took_buy = True

        if took_buy:
            ask_px = max(ask_px, ba + tick)
        if took_sell:
            bid_px = min(bid_px, bb - tick)

        step_k = max(1, int(round(vol / tick)))
        offsets = [0, step_k, 3 * step_k]
        fracs = [1.0, 0.7, 0.5]
        bsz = self.max_qty * max(0.0, min(1.0, 1.0 - inv))
        asz = self.max_qty * max(0.0, min(1.0, 1.0 + inv))

        for off, fr in zip(offsets, fracs):
            if len(orders) >= self.max_orders:
                break
            q = int(min(self.max_qty, buy_room, round(bsz * fr)))
            px = bid_px - off * tick
            if q > 0 and px > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._rp(px), "qty": q})
                buy_room -= q
            if len(orders) >= self.max_orders:
                break
            q = int(min(self.max_qty, sell_room, round(asz * fr)))
            px = ask_px + off * tick
            if q > 0 and px > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._rp(px), "qty": q})
                sell_room -= q

        # ------------------------------------------------------ state update
        self.prev_mid = mid
        self.prev_bb = bb
        self.prev_ba = ba
        self.prev_bq = bq0
        self.prev_aq = aq0

        return orders[: self.max_orders]
