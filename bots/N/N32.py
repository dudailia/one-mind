import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01) or 0.01)
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.ndig = max(0, int(math.ceil(-math.log10(self.tick) - 1e-9)))

        # Online ridge regression of H-step mid change on microstructure features
        self.H = 5
        self.nf = 5
        self.A = np.zeros((self.nf, self.nf))
        self.bvec = np.zeros(self.nf)
        self.w = np.zeros(self.nf)
        self.lam = 0.998
        self.n_upd = 0
        self.pending = []
        self.sse = 0.0
        self.sst = 0.0
        self.warmup = 200

        # Volatility and momentum state
        self.var = None
        self.prev_mid = None
        self.ema_fast = None
        self.ema_slow = None

        # Adaptive spread multiplier, driven by realized PnL
        self.mult = 1.0
        self.win_len = 100
        self.win_start_step = None
        self.win_start_eq = None
        self.win_vol = 0
        self.prev_pos = None

    # ------------------------------------------------------------------ utils
    def _ok(self, v):
        try:
            v = float(v)
        except Exception:
            return False
        return math.isfinite(v) and v > 0

    def _floor_px(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, self.ndig)

    def _ceil_px(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, self.ndig)

    @staticmethod
    def _clip(v, lo, hi):
        return lo if v < lo else (hi if v > hi else v)

    # ------------------------------------------------------------------ main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        step = int(obs.get("step", 0))
        mid = obs.get("mid")
        if not self._ok(mid):
            return []
        mid = float(mid)

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._ok(bb):
            bb = bids[0][0] if bids and self._ok(bids[0][0]) else mid - tick
        if not self._ok(ba):
            ba = asks[0][0] if asks and self._ok(asks[0][0]) else mid + tick
        bb = float(bb)
        ba = float(ba)
        if ba <= bb:
            bb = mid - tick
            ba = mid + tick
        spread = max(ba - bb, tick)

        pos = int(obs.get("position", 0) or 0)
        cash = float(obs.get("cash", 0.0) or 0.0)

        # ---------------- volatility / momentum
        d = 0.0
        if self.prev_mid is not None:
            d = mid - self.prev_mid
        if self.var is None:
            self.var = max(d * d, tick * tick)
        else:
            self.var = 0.97 * self.var + 0.03 * d * d
        self.prev_mid = mid
        sigma = math.sqrt(max(self.var, 1e-12))
        sigma_h = sigma * math.sqrt(self.H)

        if self.ema_fast is None:
            self.ema_fast = mid
            self.ema_slow = mid
        else:
            self.ema_fast += 0.3 * (mid - self.ema_fast)
            self.ema_slow += 0.05 * (mid - self.ema_slow)

        # ---------------- features
        bq1 = float(bids[0][1]) if bids else 0.0
        aq1 = float(asks[0][1]) if asks else 0.0
        if bq1 + aq1 > 0:
            micro = (bb * aq1 + ba * bq1) / (bq1 + aq1)
        else:
            micro = mid
        micro_off = (micro - mid) / tick

        B = 0.0
        Aq = 0.0
        for i, lvl in enumerate(bids[:5]):
            B += float(lvl[1]) / (i + 1.0)
        for i, lvl in enumerate(asks[:5]):
            Aq += float(lvl[1]) / (i + 1.0)
        imb = (B - Aq) / (B + Aq) if (B + Aq) > 0 else 0.0

        tv = obs.get("trade_volumes") or []
        tv = tv[-20:]
        num = 0.0
        den = 0.0
        n = len(tv)
        for j, v in enumerate(tv):
            wgt = 0.9 ** (n - 1 - j)
            v = float(v)
            num += wgt * v
            den += wgt * abs(v)
        flow = num / den if den > 0 else 0.0

        mom = self._clip((self.ema_fast - self.ema_slow) / tick, -50.0, 50.0)
        lastret = self._clip(d / tick, -50.0, 50.0)
        x = np.array([self._clip(micro_off, -50.0, 50.0), imb, flow, mom, lastret])

        # ---------------- update model with matured samples
        keep = []
        for (s0, m0, x0, p0) in self.pending:
            if step - s0 >= self.H:
                y = (mid - m0) / tick
                y = self._clip(y, -200.0, 200.0)
                self.A = self.lam * self.A + np.outer(x0, x0)
                self.bvec = self.lam * self.bvec + x0 * y
                self.sse = self.lam * self.sse + (y - p0) ** 2
                self.sst = self.lam * self.sst + y * y
                self.n_upd += 1
            else:
                keep.append((s0, m0, x0, p0))
        self.pending = keep[-60:]

        if self.n_upd >= 50 and step % 5 == 0:
            ridge = 1.0 + 1e-3 * float(np.trace(self.A))
            try:
                self.w = np.linalg.solve(self.A + ridge * np.eye(self.nf), self.bvec)
            except Exception:
                pass

        raw_pred = float(self.w @ x)
        if not math.isfinite(raw_pred):
            raw_pred = 0.0
        self.pending.append((step, mid, x, raw_pred))

        if self.n_upd >= self.warmup and self.sst > 0:
            skill = 1.0 - self.sse / self.sst
            conf = self._clip(skill * 8.0, 0.0, 1.0)
            pred = conf * raw_pred * tick
        else:
            conf = 0.0
            pred = 0.5 * (micro - mid)
        cap = max(3.0 * sigma_h, 2.0 * spread)
        pred = self._clip(pred, -cap, cap)

        # ---------------- adaptive spread multiplier from realized PnL
        eq = cash + pos * mid
        if self.prev_pos is not None:
            self.win_vol += abs(pos - self.prev_pos)
        self.prev_pos = pos
        if self.win_start_step is None:
            self.win_start_step = step
            self.win_start_eq = eq
        elif step - self.win_start_step >= self.win_len:
            pnl = eq - self.win_start_eq
            if self.win_vol > 0:
                if pnl < 0:
                    self.mult = min(3.0, self.mult * 1.2)
                else:
                    self.mult = max(0.75, self.mult * 0.95)
            self.win_start_step = step
            self.win_start_eq = eq
            self.win_vol = 0

        # ---------------- quoting
        orders = []
        inv = pos / float(self.max_pos) if self.max_pos > 0 else 0.0
        buy_cap = max(0, self.max_pos - pos)
        sell_cap = max(0, self.max_pos + pos)

        # Aggressive taking when the model has demonstrated skill and edge is large
        if conf > 0.0:
            edge = abs(pred) - 0.5 * spread
            thresh = max(tick, 0.5 * spread)
            if edge > thresh:
                q = int(min(self.max_qty, max(1, round(5.0 * edge / thresh))))
                if pred > 0 and inv < 0.6:
                    q = min(q, buy_cap, int(0.6 * self.max_pos) - pos)
                    if q > 0:
                        orders.append({"side": "buy", "type": "market", "qty": int(q)})
                        buy_cap -= q
                elif pred < 0 and inv > -0.6:
                    q = min(q, sell_cap, pos + int(0.6 * self.max_pos))
                    if q > 0:
                        orders.append({"side": "sell", "type": "market", "qty": int(q)})
                        sell_cap -= q

        # Emergency inventory reduction at the extremes
        if inv >= 0.95 and pred <= 0 and sell_cap > 0 and not orders:
            orders.append({"side": "sell", "type": "market", "qty": 5})
            sell_cap -= 5
        elif inv <= -0.95 and pred >= 0 and buy_cap > 0 and not orders:
            orders.append({"side": "buy", "type": "market", "qty": 5})
            buy_cap -= 5

        base_h = 0.5 * spread
        if spread >= 3.0 * tick - 1e-9:
            base_h -= tick
        base_h = max(base_h, tick, 0.25 * sigma_h)
        h = base_h * self.mult

        skew = inv * max(spread, sigma_h, 2.0 * tick)
        res = mid + pred - skew

        bid_p = min(res - h, ba - tick)
        ask_p = max(res + h, bb + tick)
        if inv >= 0.7:
            ask_p = min(ask_p, ba)
        if inv <= -0.7:
            bid_p = max(bid_p, bb)
        bid_p = self._floor_px(min(bid_p, ba - tick))
        ask_p = self._ceil_px(max(ask_p, bb + tick))
        if ask_p <= bid_p:
            ask_p = round(bid_p + tick, self.ndig)

        fb = self._clip(1.0 - inv, 0.0, 1.0) if inv > 0 else 1.0
        fs = self._clip(1.0 + inv, 0.0, 1.0) if inv < 0 else 1.0
        if inv >= 0.9:
            fb = 0.0
        if inv <= -0.9:
            fs = 0.0

        spacing = max(tick, round(0.6 * h / tick) * tick)
        levels = 3
        slots = self.max_orders - len(orders)
        per_side = max(0, min(levels, slots // 2))

        buys = []
        sells = []
        for i in range(per_side):
            qb = int(round(self.max_qty * fb))
            qb = min(qb, self.max_qty, buy_cap)
            if qb > 0:
                p = self._floor_px(bid_p - i * spacing)
                if p > 0:
                    buys.append({"side": "buy", "type": "limit", "price": p, "qty": int(qb)})
                    buy_cap -= qb
            qs = int(round(self.max_qty * fs))
            qs = min(qs, self.max_qty, sell_cap)
            if qs > 0:
                p = self._ceil_px(ask_p + i * spacing)
                if p > 0:
                    sells.append({"side": "sell", "type": "limit", "price": p, "qty": int(qs)})
                    sell_cap -= qs

        orders.extend(buys)
        orders.extend(sells)
        return orders[: self.max_orders]
