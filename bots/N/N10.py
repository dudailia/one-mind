import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # State
        self.prev_mid = None
        self.var_ema = None
        self.fast_ema = None
        self.slow_ema = None
        self.spread_ema = None
        self.prev_pos = 0
        self.prev_res_mid = None
        self.toxicity = 0.0  # running measure of adverse selection on our fills

        # Parameters
        self.vol_alpha = 0.05
        self.fast_alpha = 0.3
        self.slow_alpha = 0.05
        self.flow_window = 20
        self.flow_coef = 0.35       # fraction of half-spread shifted by trade flow
        self.imb_coef = 0.25        # fraction of half-spread shifted by book imbalance
        self.mom_coef = 0.3         # weight on short-term momentum
        self.inv_coef = 1.2         # inventory skew strength
        self.vol_mult = 0.6         # half-width in units of sigma
        self.min_edge_ticks = 0.5   # minimum expected edge to post a non-reducing quote
        self.layers = 3

    # ------------------------------------------------------------------ utils
    def _rp(self, x):
        n = round(x / self.tick)
        return round(n * self.tick, 8)

    def _floor(self, x):
        return round(math.floor(x / self.tick + 1e-9) * self.tick, 8)

    def _ceil(self, x):
        return round(math.ceil(x / self.tick - 1e-9) * self.tick, 8)

    @staticmethod
    def _ok(x):
        try:
            return x is not None and math.isfinite(float(x))
        except Exception:
            return False

    # ------------------------------------------------------------------ main
    def on_tick(self, obs: dict) -> list:
        try:
            orders = self._run(obs)
            return self._sanitize(orders, obs)
        except Exception:
            return []

    def _sanitize(self, orders, obs):
        out = []
        try:
            pos = int(obs.get("position", 0))
        except Exception:
            pos = 0
        buy_cap = max(0, self.max_pos - pos)
        sell_cap = max(0, self.max_pos + pos)
        for o in orders:
            if len(out) >= self.max_orders:
                break
            q = int(min(self.max_qty, max(0, int(o.get("qty", 0)))))
            if o["side"] == "buy":
                q = min(q, buy_cap)
                if q <= 0:
                    continue
                buy_cap -= q
            else:
                q = min(q, sell_cap)
                if q <= 0:
                    continue
                sell_cap -= q
            d = {"side": o["side"], "type": o["type"], "qty": q}
            if o["type"] == "limit":
                p = float(o["price"])
                if not math.isfinite(p) or p <= 0:
                    continue
                d["price"] = self._rp(p)
            out.append(d)
        return out

    def _run(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")

        bb = float(bb) if self._ok(bb) and float(bb) > 0 else None
        ba = float(ba) if self._ok(ba) and float(ba) > 0 else None
        mid = float(mid) if self._ok(mid) and float(mid) > 0 else None

        if bb is None and bids:
            try:
                bb = float(bids[0][0])
            except Exception:
                bb = None
        if ba is None and asks:
            try:
                ba = float(asks[0][0])
            except Exception:
                ba = None

        if mid is None:
            if bb is not None and ba is not None:
                mid = 0.5 * (bb + ba)
            elif self.prev_mid is not None:
                mid = self.prev_mid
            else:
                return []
        if bb is None or ba is None or ba <= bb:
            # One-sided or crossed/locked book: quote conservatively around mid
            bb = self._floor(mid - tick)
            ba = self._ceil(mid + tick)
            if ba <= bb:
                ba = bb + tick
        spread = max(tick, ba - bb)

        # ----------------------------------------------------- volatility
        if self.prev_mid is not None:
            dm = mid - self.prev_mid
            if self.var_ema is None:
                self.var_ema = dm * dm
            else:
                self.var_ema = (1 - self.vol_alpha) * self.var_ema + self.vol_alpha * dm * dm
        sigma = math.sqrt(self.var_ema) if self.var_ema is not None else spread
        sigma = max(sigma, 0.5 * tick)

        if self.spread_ema is None:
            self.spread_ema = spread
        else:
            self.spread_ema = 0.95 * self.spread_ema + 0.05 * spread

        # ----------------------------------------------------- momentum
        if self.fast_ema is None:
            self.fast_ema = mid
            self.slow_ema = mid
        else:
            self.fast_ema += self.fast_alpha * (mid - self.fast_ema)
            self.slow_ema += self.slow_alpha * (mid - self.slow_ema)
        mom = self.fast_ema - self.slow_ema
        mom = max(-2 * sigma, min(2 * sigma, mom))

        # ----------------------------------------------------- adverse selection tracking
        # If we got filled last step, check whether mid moved against the fill direction.
        if self.prev_res_mid is not None:
            dpos = pos - self.prev_pos
            if dpos != 0:
                move = (mid - self.prev_res_mid) * (1 if dpos > 0 else -1)
                # move < 0 means price went against us after we traded
                adverse = max(0.0, -move) / max(sigma, tick)
                self.toxicity = 0.9 * self.toxicity + 0.1 * min(adverse, 3.0)
            else:
                self.toxicity *= 0.995

        # ----------------------------------------------------- book signals
        bq = 0.0
        aq = 0.0
        try:
            bq0 = float(bids[0][1]) if bids else 0.0
            aq0 = float(asks[0][1]) if asks else 0.0
        except Exception:
            bq0, aq0 = 0.0, 0.0
        try:
            for i, lvl in enumerate(bids[:3]):
                bq += float(lvl[1]) / (1 + i)
            for i, lvl in enumerate(asks[:3]):
                aq += float(lvl[1]) / (1 + i)
        except Exception:
            bq, aq = bq0, aq0

        if bq0 + aq0 > 0:
            micro = (bb * aq0 + ba * bq0) / (bq0 + aq0)
        else:
            micro = mid
        micro = min(max(micro, bb), ba)

        depth_imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        # ----------------------------------------------------- trade flow
        vols = obs.get("trade_volumes") or []
        flow = 0.0
        if vols:
            try:
                v = np.asarray(vols[-self.flow_window:], dtype=float)
                v = v[np.isfinite(v)]
                if v.size > 0:
                    w = np.linspace(0.3, 1.0, v.size)
                    tot = float(np.sum(np.abs(v) * w))
                    if tot > 0:
                        flow = float(np.sum(v * w)) / tot
            except Exception:
                flow = 0.0

        half_spread = 0.5 * spread
        fair = (micro
                + self.flow_coef * flow * half_spread
                + self.imb_coef * depth_imb * half_spread
                + self.mom_coef * mom)

        # ----------------------------------------------------- inventory skew
        inv = pos / float(self.max_pos) if self.max_pos > 0 else 0.0
        risk_unit = max(half_spread, 2.0 * sigma, tick)
        reservation = fair - self.inv_coef * inv * risk_unit * (1.0 + abs(inv))

        # ----------------------------------------------------- quote width
        tox_widen = 1.0 + 0.5 * min(self.toxicity, 2.0)
        hw = max(0.5 * tick, self.vol_mult * sigma * tox_widen, 0.35 * spread)
        if spread <= tick + 1e-9:
            hw = max(hw, 0.5 * tick)

        bid_px = self._floor(reservation - hw)
        ask_px = self._ceil(reservation + hw)

        # Stay passive: never cross
        bid_px = min(bid_px, self._rp(ba - tick))
        ask_px = max(ask_px, self._rp(bb + tick))
        # Don't step more than one tick inside the touch unless the spread is wide
        if spread > 3 * tick:
            bid_px = min(bid_px, self._rp(bb + 2 * tick) if spread > 5 * tick else self._rp(bb + tick))
            ask_px = max(ask_px, self._rp(ba - 2 * tick) if spread > 5 * tick else self._rp(ba - tick))
        if ask_px <= bid_px:
            if inv > 0:
                bid_px = self._rp(ask_px - tick)
            else:
                ask_px = self._rp(bid_px + tick)

        orders = []
        buy_cap = max(0, self.max_pos - pos)
        sell_cap = max(0, self.max_pos + pos)
        min_edge = self.min_edge_ticks * tick

        # ----------------------------------------------------- risk reduction
        hard = 0.85 * self.max_pos
        if abs(pos) >= hard:
            q = min(self.max_qty, abs(pos) - int(0.6 * self.max_pos))
            q = max(1, q)
            if pos > 0:
                # sell marketably at best bid (price-protected)
                orders.append({"side": "sell", "type": "limit", "price": bb, "qty": q})
                sell_cap -= q
            else:
                orders.append({"side": "buy", "type": "limit", "price": ba, "qty": q})
                buy_cap -= q

        # ----------------------------------------------------- opportunistic taking
        take_edge = max(tick, 1.5 * sigma)
        if not orders and spread <= 2 * tick + 1e-9:
            if fair - ba > take_edge and pos < 0.5 * self.max_pos and buy_cap > 0:
                q = min(self.max_qty // 2 or 1, buy_cap)
                orders.append({"side": "buy", "type": "limit", "price": ba, "qty": q})
                buy_cap -= q
            elif bb - fair > take_edge and pos > -0.5 * self.max_pos and sell_cap > 0:
                q = min(self.max_qty // 2 or 1, sell_cap)
                orders.append({"side": "sell", "type": "limit", "price": bb, "qty": q})
                sell_cap -= q

        # ----------------------------------------------------- passive layered quotes
        slots = self.max_orders - len(orders)
        layers = max(1, min(self.layers, slots // 2))

        base = self.max_qty
        buy_scale = max(0.0, 1.0 - max(0.0, inv)) ** 1.5
        sell_scale = max(0.0, 1.0 + min(0.0, inv)) ** 1.5
        # toxicity reduces size
        tox_scale = 1.0 / (1.0 + 0.5 * self.toxicity)

        step_gap = max(tick, self._rp(max(sigma, tick)))

        for i in range(layers):
            p_b = self._rp(bid_px - i * step_gap)
            p_a = self._rp(ask_px + i * step_gap)
            layer_scale = 1.0 if i == 0 else 0.7

            # bid
            reducing_b = pos < 0
            edge_b = fair - p_b
            if buy_cap > 0 and p_b > 0 and (edge_b >= min_edge or reducing_b):
                q = int(round(base * buy_scale * tox_scale * layer_scale))
                if reducing_b:
                    q = max(q, min(self.max_qty, -pos))
                q = min(q, self.max_qty, buy_cap)
                if q > 0:
                    orders.append({"side": "buy", "type": "limit", "price": p_b, "qty": q})
                    buy_cap -= q

            # ask
            reducing_a = pos > 0
            edge_a = p_a - fair
            if sell_cap > 0 and (edge_a >= min_edge or reducing_a):
                q = int(round(base * sell_scale * tox_scale * layer_scale))
                if reducing_a:
                    q = max(q, min(self.max_qty, pos))
                q = min(q, self.max_qty, sell_cap)
                if q > 0:
                    orders.append({"side": "sell", "type": "limit", "price": p_a, "qty": q})
                    sell_cap -= q

            if len(orders) >= self.max_orders:
                break

        # ----------------------------------------------------- state update
        self.prev_mid = mid
        self.prev_res_mid = mid
        self.prev_pos = pos

        return orders[: self.max_orders]
