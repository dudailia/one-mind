import math
import numpy as np


class Strategy:
    """
    Self-calibrating adaptive liquidity provider.

    Ideas used:
      1. Online recursive-least-squares (with forgetting) learns, from this
         session's own data, how microstructure features predict the H-step
         mid move. The prediction is gated by measured out-of-sample skill:
         if the model has no skill, it has no influence.
      2. Fill-markout feedback loop: every own fill is followed for H steps.
         If fills are being run over (adverse selection), the quote width
         multiplier expands automatically. If fills are profitable, it
         tightens. The spread is learned rather than assumed.
      3. Nonlinear inventory-aware reservation price with layered quotes.
         Size shrinks on the side that would grow inventory.
      4. Opportunistic small aggressive trades only when the learned signal
         is both skillful and larger than the cost of crossing.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))

        # online model
        self.H = 8
        self.nf = 6
        self.theta = np.zeros(self.nf)
        self.P = np.eye(self.nf) * 5.0
        self.lam = 0.997
        self.hist = []
        self.n_upd = 0
        self.err_e = 1.0
        self.var_e = 1.0

        # market state
        self.vol = self.tick
        self.spr_e = None
        self.vwap = None
        self.prev_mid = None
        self.prev_trades = None
        self.of = 0.0
        self.tvol = 0.0

        # own fills / markout
        self.prev_pos = 0
        self.prev_cash = None
        self.fills = []
        self.wm = 1.0
        self.last_take = -1000

    # ------------------------------------------------------------------ utils
    def _fin(self, x):
        try:
            x = float(x)
        except Exception:
            return None
        if math.isnan(x) or math.isinf(x):
            return None
        return x

    def _floor_px(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, 10)

    def _ceil_px(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, 10)

    # ------------------------------------------------------------------- main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        step = int(obs.get("step", 0))
        mid = self._fin(obs.get("mid"))
        if mid is None or mid <= 0:
            return []
        bb = self._fin(obs.get("best_bid"))
        ba = self._fin(obs.get("best_ask"))
        if bb is None or bb <= 0:
            bb = mid - tick
        if ba is None or ba <= 0:
            ba = mid + tick
        if ba <= bb:
            ba = bb + tick
        spread = ba - bb
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))
        cash = self._fin(obs.get("cash"))
        if cash is None:
            cash = 0.0

        # ---------------- volatility / spread estimates
        if self.spr_e is None:
            self.spr_e = spread
        else:
            self.spr_e = 0.97 * self.spr_e + 0.03 * spread
        ret = 0.0
        if self.prev_mid is not None:
            ret = mid - self.prev_mid
            self.vol = 0.97 * self.vol + 0.03 * abs(ret)
        vol = max(self.vol, 0.5 * tick)

        # ---------------- depth-weighted book imbalance
        w = (1.0, 0.6, 0.36, 0.2, 0.1)
        B = 0.0
        A = 0.0
        for i in range(min(5, len(bids))):
            try:
                B += w[i] * float(bids[i][1])
            except Exception:
                pass
        for i in range(min(5, len(asks))):
            try:
                A += w[i] * float(asks[i][1])
            except Exception:
                pass
        imb = (B - A) / (B + A) if (B + A) > 0 else 0.0

        # L1 microprice deviation
        try:
            bq = float(bids[0][1]) if bids else 0.0
            aq = float(asks[0][1]) if asks else 0.0
        except Exception:
            bq, aq = 0.0, 0.0
        if bq + aq > 0:
            micro = (bb * aq + ba * bq) / (bq + aq)
            micro_f = (micro - mid) / max(spread, tick)
        else:
            micro_f = 0.0

        # ---------------- new trades detection
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        cur = list(zip(tp, tv))
        new = cur
        if self.prev_trades is not None:
            prev = self.prev_trades
            n = len(cur)
            lp = len(prev)
            new = cur
            for k in range(0, n + 1):
                m = n - k
                if m == 0:
                    new = cur
                    break
                if m <= lp and cur[:m] == prev[lp - m:]:
                    new = cur[m:]
                    break
        self.prev_trades = cur

        self.of *= 0.85
        self.tvol *= 0.85
        for p, v in new:
            p = self._fin(p)
            v = self._fin(v)
            if p is None or v is None:
                continue
            self.of += v
            self.tvol += abs(v)
            if self.vwap is None:
                self.vwap = p
            else:
                self.vwap += 0.05 * (p - self.vwap)
        if self.vwap is None:
            self.vwap = mid
        flow = self.of / (self.tvol + 1e-9) if self.tvol > 0 else 0.0
        dev = (mid - self.vwap) / max(3.0 * vol, tick)
        dev = max(-3.0, min(3.0, dev))
        ret_f = max(-3.0, min(3.0, ret / vol))

        x = np.array([1.0, imb, flow, dev, micro_f, ret_f])

        # ---------------- online RLS update with matured sample
        self.hist.append((mid, vol, x))
        if len(self.hist) > self.H:
            m0, v0, x0 = self.hist.pop(0)
            y = (mid - m0) / max(v0, 1e-9)
            y = max(-6.0, min(6.0, y))
            yhat = float(self.theta @ x0)
            self.err_e = 0.995 * self.err_e + 0.005 * (y - yhat) ** 2
            self.var_e = 0.995 * self.var_e + 0.005 * y * y
            Pk = self.P @ x0
            denom = self.lam + float(x0 @ Pk)
            if denom > 1e-12:
                K = Pk / denom
                self.theta = self.theta + K * (y - yhat)
                self.P = (self.P - np.outer(K, Pk)) / self.lam
                tr = float(np.trace(self.P))
                if not (tr < 1e4) or math.isnan(tr):
                    self.P = np.eye(self.nf) * 5.0
            self.theta = np.clip(self.theta, -10.0, 10.0)
            self.n_upd += 1

        skill = 1.0 - self.err_e / max(self.var_e, 1e-12)
        conf = 0.0
        if self.n_upd > 300:
            conf = max(0.0, min(1.0, skill * 3.0))
        pred = conf * float(self.theta @ x) * vol
        cap = 3.0 * max(self.spr_e, tick)
        pred = max(-cap, min(cap, pred))
        if math.isnan(pred):
            pred = 0.0

        # ---------------- own fills and markout feedback
        if self.prev_cash is not None:
            dpos = pos - self.prev_pos
            if dpos != 0:
                dcash = cash - self.prev_cash
                fp = -dcash / dpos
                if not (abs(fp - mid) < 10.0 * max(self.spr_e, tick) + 10 * vol):
                    fp = self.prev_mid if self.prev_mid is not None else mid
                self.fills.append((step, 1 if dpos > 0 else -1, fp))
                if len(self.fills) > 200:
                    self.fills = self.fills[-200:]
        keep = []
        norm = max(self.spr_e, tick)
        for fs, sg, fp in self.fills:
            if step - fs >= self.H:
                mo = sg * (mid - fp) / norm
                mo = max(-3.0, min(3.0, mo))
                self.wm *= math.exp(-0.03 * (mo - 0.25))
                self.wm = max(0.5, min(3.0, self.wm))
            else:
                keep.append((fs, sg, fp))
        self.fills = keep
        self.prev_pos = pos
        self.prev_cash = cash
        self.prev_mid = mid

        # ---------------- quoting
        q = pos / float(self.maxp) if self.maxp > 0 else 0.0
        half = self.wm * max(0.5 * self.spr_e, vol, tick)
        res = mid + 0.6 * pred - half * (1.5 * q + 2.0 * q ** 3)

        bid0 = res - half
        ask0 = res + half
        bid_cap = min(bb + tick, ba - tick) if spread > 2 * tick + 1e-9 else bb
        ask_cap = max(ba - tick, bb + tick) if spread > 2 * tick + 1e-9 else ba
        bid0 = min(bid0, bid_cap)
        ask0 = max(ask0, ask_cap)

        orders = []
        buy_cap = self.maxp - pos
        sell_cap = self.maxp + pos

        # aggressive opportunistic take
        if conf > 0.3 and step - self.last_take >= 3:
            if pred > spread and buy_cap > 0 and q < 0.6:
                qty = min(5, self.maxq, buy_cap)
                if qty > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(qty)})
                    buy_cap -= qty
                    self.last_take = step
            elif pred < -spread and sell_cap > 0 and q > -0.6:
                qty = min(5, self.maxq, sell_cap)
                if qty > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(qty)})
                    sell_cap -= qty
                    self.last_take = step

        # emergency inventory relief
        if abs(q) > 0.9 and len(orders) == 0:
            if q > 0 and pred <= 0:
                qty = min(5, self.maxq, sell_cap)
                if qty > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(qty)})
                    sell_cap -= qty
            elif q < 0 and pred >= 0:
                qty = min(5, self.maxq, buy_cap)
                if qty > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(qty)})
                    buy_cap -= qty

        step_off = max(tick, half)
        bid_levels = [bid0, bid0 - step_off, bid0 - 2.5 * step_off]
        ask_levels = [ask0, ask0 + step_off, ask0 + 2.5 * step_off]
        s_buy0 = max(1, int(self.maxq * max(0.0, min(1.0, 1.2 - q))))
        s_sell0 = max(1, int(self.maxq * max(0.0, min(1.0, 1.2 + q))))

        used_b = set()
        for i, p in enumerate(bid_levels):
            if len(orders) >= self.maxo or buy_cap <= 0:
                break
            px = self._floor_px(p)
            if px <= 0 or px >= ba or px in used_b:
                continue
            qty = s_buy0 if i == 0 else self.maxq
            qty = int(min(qty, self.maxq, buy_cap))
            if qty <= 0:
                continue
            used_b.add(px)
            orders.append({"side": "buy", "type": "limit", "price": px, "qty": qty})
            buy_cap -= qty

        used_a = set()
        for i, p in enumerate(ask_levels):
            if len(orders) >= self.maxo or sell_cap <= 0:
                break
            px = self._ceil_px(p)
            if px <= 0 or px <= bb or px in used_a:
                continue
            qty = s_sell0 if i == 0 else self.maxq
            qty = int(min(qty, self.maxq, sell_cap))
            if qty <= 0:
                continue
            used_a.add(px)
            orders.append({"side": "sell", "type": "limit", "price": px, "qty": qty})
            sell_cap -= qty

        return orders[: self.maxo]
