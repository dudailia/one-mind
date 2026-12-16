import math
import numpy as np


class Strategy:
    """
    Flow-regime market maker with self-calibrating toxicity.

    Ideas:
      1. Impact regime: the slope of trade-to-trade price change on signed
         trade size (a Kyle-lambda estimate) is compared with its own
         long-run level. When impact is unusually high, flow is informed and
         we lean with it. When impact is unusually low or negative, large
         flow is being absorbed by hidden liquidity and we fade it.
      2. Online shrinkage regression: an exponentially forgetting ridge
         regression maps book and flow features to the next H-step mid move.
         It is shrunk toward a volatility-scaled prior, so it never blows up
         and adapts to the synthetic market's actual dynamics.
      3. Markout-driven toxicity: our own fills are inferred from cash and
         position deltas, then scored H steps later. Persistent adverse
         markouts widen quotes and raise the bar for taking; good markouts
         tighten them.
      4. Nonlinear inventory skew, plus layered passive quotes whose size
         shrinks on the side that would grow inventory.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.maxpos = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.dec = max(0, int(round(-math.log10(self.tick)))) + 1

        self.H = 5
        self.nf = 4
        self.A = np.zeros((self.nf, self.nf))
        self.b = np.zeros(self.nf)
        self.forget = 0.995
        self.ridge = 40.0
        self.hist = []

        self.prev_mid = None
        self.prev_pos = None
        self.prev_cash = None
        self.vol = None
        self.lam_long = None
        self.fills = []
        self.mk = 0.0

    # ------------------------------------------------------------------ utils
    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, self.dec)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._step(obs)
        except Exception:
            return []

    # ------------------------------------------------------------------- core
    def _step(self, obs):
        tick = self.tick
        mid = float(obs.get("mid", float("nan")))
        if not math.isfinite(mid) or mid <= 0:
            return []
        step = int(obs.get("step", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        bb = obs.get("best_bid", None)
        ba = obs.get("best_ask", None)
        bb = float(bb) if bb is not None and math.isfinite(float(bb)) else mid - tick
        ba = float(ba) if ba is not None and math.isfinite(float(ba)) else mid + tick
        if ba <= bb:
            bb, ba = mid - tick / 2.0, mid + tick / 2.0
        spread = max(ba - bb, tick)

        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))

        # -------- volatility (EWMA of absolute mid changes)
        if self.prev_mid is not None:
            d = abs(mid - self.prev_mid)
            self.vol = d if self.vol is None else 0.97 * self.vol + 0.03 * d
        vol = max(self.vol if self.vol is not None else tick, 0.5 * tick)

        # -------- infer own fills and score markouts
        if self.prev_pos is not None:
            dpos = pos - self.prev_pos
            dcash = cash - self.prev_cash
            if dpos != 0:
                px = -dcash / dpos
                ref = self.prev_mid if self.prev_mid is not None else mid
                if math.isfinite(px) and abs(px - ref) < 10.0 * (spread + vol) + 5 * tick:
                    self.fills.append((step, 1.0 if dpos > 0 else -1.0, px))
        keep = []
        for (s, sg, px) in self.fills:
            if step - s >= self.H:
                m = sg * (mid - px)
                self.mk = 0.96 * self.mk + 0.04 * m
            else:
                keep.append((s, sg, px))
        self.fills = keep[-50:]
        z = self.mk / (0.5 * spread + vol)
        tox = min(2.5, max(0.8, 1.0 - 0.6 * z))

        # -------- book shape: distance-weighted depth imbalance + microprice
        wb = 0.0
        for lvl in bids[:5]:
            p, q = float(lvl[0]), float(lvl[1])
            dist = max(0.0, (bb - p) / tick)
            wb += q / (1.0 + 0.5 * dist)
        wa = 0.0
        for lvl in asks[:5]:
            p, q = float(lvl[0]), float(lvl[1])
            dist = max(0.0, (p - ba) / tick)
            wa += q / (1.0 + 0.5 * dist)
        imb = (wb - wa) / (wb + wa) if (wb + wa) > 0 else 0.0

        qb0 = float(bids[0][1]) if bids else 0.0
        qa0 = float(asks[0][1]) if asks else 0.0
        if qb0 + qa0 > 0:
            micro = (bb * qa0 + ba * qb0) / (qb0 + qa0)
        else:
            micro = mid
        micro_dev = (micro - mid) / spread

        # -------- trade flow and impact regime
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        n = min(len(tp), len(tv))
        flow = 0.0
        regime = 0.0
        if n >= 8:
            p = np.asarray(tp[-n:], dtype=float)
            v = np.asarray(tv[-n:], dtype=float)
            w = 0.9 ** np.arange(n)[::-1]
            den = float(np.sum(w * np.abs(v)))
            if den > 1e-12:
                flow = float(np.sum(w * v)) / den
            dp = np.diff(p)
            sv = v[1:]
            svc = sv - sv.mean()
            vs = float(np.mean(svc * svc))
            if vs > 1e-12:
                lam = float(np.mean(svc * (dp - dp.mean()))) / vs
                if math.isfinite(lam):
                    a = abs(lam) + 1e-12
                    self.lam_long = a if self.lam_long is None else 0.99 * self.lam_long + 0.01 * a
                    r = lam / (self.lam_long + 1e-12)
                    regime = math.tanh(1.5 * (r - 1.0))

        x = np.array([imb, flow * regime, flow, micro_dev], dtype=float)
        x = np.clip(x, -3.0, 3.0)

        # -------- online shrinkage regression (target: H-step mid change)
        if len(self.hist) >= self.H:
            x_old, m_old = self.hist.pop(0)
            y = mid - m_old
            lim = 10.0 * vol * math.sqrt(self.H) + spread
            y = max(-lim, min(lim, y))
            self.A = self.forget * self.A + np.outer(x_old, x_old)
            self.b = self.forget * self.b + x_old * y
        self.hist.append((x, mid))

        beta0 = vol * np.array([0.8, 1.0, 0.15, 0.5])
        M = self.A + self.ridge * np.eye(self.nf)
        beta = np.linalg.solve(M, self.b + self.ridge * beta0)
        pred = float(beta @ x)
        cap = 3.0 * vol + spread
        if not math.isfinite(pred):
            pred = 0.0
        pred = max(-cap, min(cap, pred))
        fair = mid + pred

        # -------- inventory skew (nonlinear)
        q = pos / float(self.maxpos) if self.maxpos > 0 else 0.0
        skew = q * (0.6 * spread + 2.0 * vol) * (1.0 + 1.5 * q * q)
        res = fair - skew

        # -------- quoting band
        hw = max(tick, 0.35 * spread + 0.8 * vol) * tox

        orders = []
        buy_cap = max(0, self.maxpos - pos)
        sell_cap = max(0, self.maxpos + pos)

        # -------- opportunistic taking when edge clears the bar
        thr = max(tick, 0.5 * vol + 0.1 * spread) * tox
        if buy_cap > 0 and res - ba > thr:
            qty = int(min(self.maxq, buy_cap, max(1.0, qa0) if qa0 > 0 else self.maxq))
            if qty > 0:
                orders.append({"side": "buy", "type": "market", "qty": qty})
                buy_cap -= qty
        elif sell_cap > 0 and bb - res > thr:
            qty = int(min(self.maxq, sell_cap, max(1.0, qb0) if qb0 > 0 else self.maxq))
            if qty > 0:
                orders.append({"side": "sell", "type": "market", "qty": qty})
                sell_cap -= qty

        # -------- passive layered quotes
        bid_px = math.floor((res - hw) / tick + 1e-9) * tick
        ask_px = math.ceil((res + hw) / tick - 1e-9) * tick
        bid_px = min(bid_px, ba - tick)
        ask_px = max(ask_px, bb + tick)
        if bid_px >= ask_px:
            c = round(res / tick) * tick
            bid_px = min(c - tick, ba - tick)
            ask_px = max(c + tick, bb + tick)

        gap = max(1, int(round(vol / tick)))
        n_levels = 3
        bid_scale = max(0.0, 1.0 - max(0.0, q)) ** 1.5
        ask_scale = max(0.0, 1.0 + min(0.0, q)) ** 1.5

        slots = self.maxo - len(orders)
        for i in range(n_levels):
            if slots <= 0:
                break
            size_mult = (1.0, 0.8, 0.6)[i]
            if buy_cap > 0 and slots > 0:
                qty = int(min(buy_cap, self.maxq, max(1, round(self.maxq * size_mult * bid_scale))))
                px = self._rp(bid_px - i * gap * tick)
                if qty > 0 and px > 0:
                    orders.append({"side": "buy", "type": "limit", "price": px, "qty": qty})
                    buy_cap -= qty
                    slots -= 1
            if sell_cap > 0 and slots > 0:
                qty = int(min(sell_cap, self.maxq, max(1, round(self.maxq * size_mult * ask_scale))))
                px = self._rp(ask_px + i * gap * tick)
                if qty > 0 and px > 0:
                    orders.append({"side": "sell", "type": "limit", "price": px, "qty": qty})
                    sell_cap -= qty
                    slots -= 1

        # -------- bookkeeping
        self.prev_mid = mid
        self.prev_pos = pos
        self.prev_cash = cash
        return orders[: self.maxo]
