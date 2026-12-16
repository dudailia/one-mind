import math
import numpy as np


class Strategy:
    """
    Absorption-Elasticity Market Maker.

    Idea: every step we estimate how strongly the price *should* react to the
    aggressive order flow we just observed (a running estimate of price impact
    per share). We then compare that expectation with what the price actually
    did:

      * Buyers hit the offer but the price barely moved: a hidden passive
        seller is absorbing the flow. That is bearish, so we lean short.
      * The price rose more than the flow explains: latent buying is present.
        That is bullish, so we lean long.

    This "absorption residual" is combined with three other inputs:
      * a depth-weighted book pressure term (closer levels count more),
      * a regime term: the lag-1 autocorrelation of mid changes decides whether
        recent drift is extrapolated (trending) or faded (choppy),
      * a self-learned toxicity term: the markouts of our own fills widen our
        quotes when we keep getting picked off.

    The resulting fair value drives skewed two-layer passive quotes. We take
    liquidity only when the edge clearly exceeds the noise.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.maxpos = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.dec = max(0, int(round(-math.log10(self.tick)))) + 2

        self.prev_trades = []
        self.prev_mid = None
        self.prev_d = 0.0
        self.prev_pos = 0

        # running moments
        self.e_fd = 0.0      # E[flow * dmid]
        self.e_ff = 1e-6     # E[flow^2]
        self.e_dd = 1e-6     # E[d^2]
        self.e_dd1 = 0.0     # E[d_t * d_{t-1}]
        self.vol = 1.0       # E|d| in ticks
        self.drift = 0.0     # EWMA of d in ticks
        self.absorb = 0.0    # EWMA of absorption residual
        self.flow_scale = 1.0

        # toxicity tracking
        self.pending = []    # (step, sign, mid)
        self.adverse = 0.0

    # ------------------------------------------------------------------ utils
    def _floor_px(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, self.dec)

    def _ceil_px(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, self.dec)

    @staticmethod
    def _ok(x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x)

    def _new_trades(self, prices, vols):
        cur = list(zip(prices, vols))
        prev = self.prev_trades
        new = cur
        if prev:
            lp, lc = len(prev), len(cur)
            for s in range(lp + 1):
                ov = lp - s
                if ov <= lc and prev[s:] == cur[:ov]:
                    new = cur[ov:]
                    break
        self.prev_trades = cur
        return new

    # ------------------------------------------------------------------- main
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        tick = self.tick
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        pos = int(obs.get("position", 0) or 0)
        step = int(obs.get("step", 0) or 0)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        if not self._ok(mid):
            if self._ok(bb) and self._ok(ba):
                mid = 0.5 * (bb + ba)
            else:
                return []
        if not self._ok(bb) or bb <= 0:
            bb = mid - tick
        if not self._ok(ba) or ba <= 0:
            ba = mid + tick
        if ba <= bb:
            ba = bb + tick
        spread_t = max(1.0, (ba - bb) / tick)

        # ---------------------------------------------------- flow & dynamics
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []
        n = min(len(tp), len(tv))
        new = self._new_trades(list(tp[-n:]) if n else [], list(tv[-n:]) if n else [])
        first = self.prev_mid is None
        f = 0.0
        for _, v in new:
            if self._ok(v):
                f += v
        if first:
            f = 0.0  # history at step 0 is not "new" flow

        d = 0.0 if first else (mid - self.prev_mid) / tick
        a = 0.2
        self.flow_scale = (1 - a) * self.flow_scale + a * max(1.0, abs(f))
        fn = f / self.flow_scale

        self.e_fd = (1 - 0.05) * self.e_fd + 0.05 * fn * d
        self.e_ff = (1 - 0.05) * self.e_ff + 0.05 * fn * fn
        self.e_dd = (1 - 0.05) * self.e_dd + 0.05 * d * d
        self.e_dd1 = (1 - 0.05) * self.e_dd1 + 0.05 * d * self.prev_d
        self.vol = (1 - 0.05) * self.vol + 0.05 * abs(d)
        self.drift = (1 - 0.25) * self.drift + 0.25 * d

        lam = max(0.0, self.e_fd / (self.e_ff + 1e-9))
        lam = min(lam, 5.0)
        resid = lam * fn - d  # >0 => flow was absorbed (fade it)
        resid = max(-3.0, min(3.0, resid))
        self.absorb = (1 - 0.35) * self.absorb + 0.35 * resid

        rho = self.e_dd1 / (self.e_dd + 1e-9)
        rho = max(-0.6, min(0.6, rho))

        # ---------------------------------------------------- toxicity markouts
        dp = pos - self.prev_pos
        if dp != 0 and not first:
            self.pending.append((step, 1 if dp > 0 else -1, self.prev_mid))
        keep = []
        for (s0, sg, m0) in self.pending:
            if step - s0 >= 3:
                mk = sg * (mid - m0) / tick  # positive = good fill
                self.adverse = 0.9 * self.adverse + 0.1 * (-mk)
            else:
                keep.append((s0, sg, m0))
        self.pending = keep[-20:]
        tox = max(0.0, min(3.0, self.adverse * 0.7))

        self.prev_mid = mid
        self.prev_d = d
        self.prev_pos = pos

        # ---------------------------------------------------- book pressure
        bw = aw = 0.0
        for lvl in bids[:5]:
            try:
                p, q = float(lvl[0]), float(lvl[1])
            except Exception:
                continue
            if q > 0 and math.isfinite(p):
                bw += q / (1.0 + max(0.0, (mid - p) / tick))
        for lvl in asks[:5]:
            try:
                p, q = float(lvl[0]), float(lvl[1])
            except Exception:
                continue
            if q > 0 and math.isfinite(p):
                aw += q / (1.0 + max(0.0, (p - mid) / tick))
        imb = (bw - aw) / (bw + aw) if (bw + aw) > 0 else 0.0

        # ---------------------------------------------------- fair value
        adj_t = (
            0.45 * imb * spread_t * 0.5
            - 0.6 * self.absorb
            + 1.2 * rho * self.drift
        )
        cap = max(spread_t, 3.0 * self.vol, 1.0)
        adj_t = max(-cap, min(cap, adj_t))
        if step < 20:
            adj_t *= step / 20.0
        fair = mid + adj_t * tick

        # ---------------------------------------------------- quoting
        h = max(1.0, 0.35 * spread_t, 0.8 * self.vol) + tox
        inv = pos / float(self.maxpos)
        skew = inv * (h + 1.0) * 1.5 * tick

        bid_px = self._floor_px(fair - h * tick - skew)
        ask_px = self._ceil_px(fair + h * tick - skew)
        bid_px = min(bid_px, self._floor_px(ba - tick))
        ask_px = max(ask_px, self._ceil_px(bb + tick))
        if ask_px <= bid_px:
            ask_px = round(bid_px + tick, self.dec)

        buy_room = max(0, self.maxpos - pos)
        sell_room = max(0, self.maxpos + pos)
        orders = []

        # ---------------------------------------------------- opportunistic take
        thr = 0.5 + 0.25 * self.vol + tox
        edge_buy = (fair - ba) / tick
        edge_sell = (bb - fair) / tick
        ask_q0 = int(asks[0][1]) if asks and self._ok(asks[0][1]) else self.maxq
        bid_q0 = int(bids[0][1]) if bids and self._ok(bids[0][1]) else self.maxq
        if step >= 20 and edge_buy > thr and pos < 0.6 * self.maxpos:
            q = min(self.maxq, buy_room, max(1, ask_q0))
            if q > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(ba, self.dec), "qty": int(q)})
                buy_room -= q
        elif step >= 20 and edge_sell > thr and pos > -0.6 * self.maxpos:
            q = min(self.maxq, sell_room, max(1, bid_q0))
            if q > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(bb, self.dec), "qty": int(q)})
                sell_room -= q

        # inventory relief when signal turns against a large position
        if pos > 0.85 * self.maxpos and adj_t < 0:
            q = min(self.maxq, sell_room, pos - int(0.7 * self.maxpos))
            if q > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(bb, self.dec), "qty": int(q)})
                sell_room -= q
        elif pos < -0.85 * self.maxpos and adj_t > 0:
            q = min(self.maxq, buy_room, -pos - int(0.7 * self.maxpos))
            if q > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(ba, self.dec), "qty": int(q)})
                buy_room -= q

        # ---------------------------------------------------- passive layers
        bscale = max(0.0, min(1.0, 1.0 - inv))
        sscale = max(0.0, min(1.0, 1.0 + inv))
        layers = [(0, 1.0), (2, 0.6)]
        for off, frac in layers:
            if len(orders) >= self.maxo:
                break
            q = int(round(self.maxq * frac * bscale))
            q = min(q, buy_room)
            if q > 0:
                px = round(bid_px - off * tick, self.dec)
                if px > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": px, "qty": int(q)})
                    buy_room -= q
            if len(orders) >= self.maxo:
                break
            q = int(round(self.maxq * frac * sscale))
            q = min(q, sell_room)
            if q > 0:
                px = round(ask_px + off * tick, self.dec)
                orders.append({"side": "sell", "type": "limit",
                               "price": px, "qty": int(q)})
                sell_room -= q

        return orders[: self.maxo]
