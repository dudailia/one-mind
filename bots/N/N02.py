import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.decimals = max(0, int(round(-math.log10(self.tick))))
        self.prev_mid = None
        self.var = None
        self.n_layers = 3
        self.flow_decay = 0.85
        self.flow_window = 20

    # ---------- helpers ----------
    def _fin(self, x):
        try:
            x = float(x)
        except Exception:
            return None
        if math.isnan(x) or math.isinf(x):
            return None
        return x

    def _floor_tick(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, self.decimals)

    def _ceil_tick(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, self.decimals)

    def _depth(self, levels, n):
        tot = 0.0
        w = 1.0
        for i, lv in enumerate(levels[:n]):
            try:
                q = float(lv[1])
            except Exception:
                continue
            if q > 0:
                tot += w * q
            w *= 0.6
        return tot

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        best_bid = self._fin(obs.get("best_bid"))
        best_ask = self._fin(obs.get("best_ask"))
        mid = self._fin(obs.get("mid"))
        pos = int(obs.get("position", 0) or 0)

        if best_bid is None and bids:
            best_bid = self._fin(bids[0][0])
        if best_ask is None and asks:
            best_ask = self._fin(asks[0][0])
        if mid is None:
            if best_bid is not None and best_ask is not None:
                mid = 0.5 * (best_bid + best_ask)
            else:
                return []
        if best_bid is None or best_bid <= 0:
            best_bid = mid - tick
        if best_ask is None or best_ask <= 0:
            best_ask = mid + tick
        if best_ask <= best_bid:
            return []
        spread = best_ask - best_bid
        spread_eff = max(spread, tick)

        # ----- volatility (EWMA of mid changes) -----
        if self.var is None:
            self.var = (0.5 * spread_eff) ** 2
        if self.prev_mid is not None:
            d = mid - self.prev_mid
            self.var = 0.97 * self.var + 0.03 * d * d
        self.prev_mid = mid
        sigma = math.sqrt(max(self.var, 0.0))

        # ----- order book signals -----
        bq1 = float(bids[0][1]) if bids else 0.0
        aq1 = float(asks[0][1]) if asks else 0.0
        if bq1 + aq1 > 0:
            micro = (best_bid * aq1 + best_ask * bq1) / (bq1 + aq1)
        else:
            micro = mid
        bd = self._depth(bids, 5)
        ad = self._depth(asks, 5)
        imb = (bd - ad) / (bd + ad) if (bd + ad) > 0 else 0.0

        # ----- trade flow signal -----
        vols = obs.get("trade_volumes") or []
        flow = 0.0
        if vols:
            v = np.asarray(vols[-self.flow_window:], dtype=float)
            v = v[np.isfinite(v)]
            if v.size > 0:
                w = self.flow_decay ** np.arange(v.size - 1, -1, -1)
                den = float(np.sum(w * np.abs(v)))
                if den > 0:
                    flow = float(np.sum(w * v)) / den

        # ----- fair value -----
        alpha = (0.6 * (micro - mid)
                 + 0.25 * imb * 0.5 * spread_eff
                 + flow * (0.2 * spread_eff + 0.4 * sigma))
        fair = mid + alpha

        inv = pos / float(self.max_pos) if self.max_pos > 0 else 0.0
        skew_scale = spread_eff + 2.0 * sigma + tick
        res = fair - inv * skew_scale

        half = max(0.5 * tick, 0.35 * spread_eff, 0.75 * sigma)

        orders = []
        buy_cap = self.max_pos - pos
        sell_cap = self.max_pos + pos

        # ----- risk control: flatten when near limits -----
        hard = 0.85 * self.max_pos
        target = int(0.7 * self.max_pos)
        if pos > hard and sell_cap > 0:
            q = min(self.max_qty, pos - target)
            if q > 0:
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                sell_cap -= q
                buy_cap += q
        elif pos < -hard and buy_cap > 0:
            q = min(self.max_qty, -pos - target)
            if q > 0:
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
                buy_cap -= q
                sell_cap += q

        # ----- opportunistic taking on strong signal -----
        take_thr = max(tick, 0.75 * sigma)
        if not orders:
            if fair - best_ask > take_thr and inv < 0.5 and buy_cap > 0:
                q = int(min(self.max_qty // 2 or 1, buy_cap, max(1.0, aq1)))
                if q > 0:
                    orders.append({"side": "buy", "type": "market", "qty": q})
                    buy_cap -= q
            elif best_bid - fair > take_thr and inv > -0.5 and sell_cap > 0:
                q = int(min(self.max_qty // 2 or 1, sell_cap, max(1.0, bq1)))
                if q > 0:
                    orders.append({"side": "sell", "type": "market", "qty": q})
                    sell_cap -= q

        # ----- passive quotes -----
        wide = spread > 2.0 * tick + 1e-9
        bid_px = self._floor_tick(res - half)
        bid_px = min(bid_px, self._floor_tick(best_bid + (tick if wide else 0.0)))
        bid_px = min(bid_px, self._floor_tick(best_ask - tick))

        ask_px = self._ceil_tick(res + half)
        ask_px = max(ask_px, self._ceil_tick(best_ask - (tick if wide else 0.0)))
        ask_px = max(ask_px, self._ceil_tick(best_bid + tick))

        gap = max(tick, self._floor_tick(0.5 * spread_eff + sigma))

        fb = min(1.0, max(0.0, 1.0 - inv))
        fs = min(1.0, max(0.0, 1.0 + inv))
        base_b = int(round(self.max_qty * fb))
        base_s = int(round(self.max_qty * fs))
        if fb > 0.05:
            base_b = max(1, base_b)
        if fs > 0.05:
            base_s = max(1, base_s)

        slots = self.max_orders - len(orders)
        for i in range(self.n_layers):
            if slots <= 0:
                break
            # bid layer
            pb = round(bid_px - i * gap, self.decimals)
            qb = min(base_b, buy_cap, self.max_qty)
            if qb > 0 and pb > 0 and slots > 0:
                orders.append({"side": "buy", "type": "limit", "price": float(pb), "qty": int(qb)})
                buy_cap -= qb
                slots -= 1
            # ask layer
            pa = round(ask_px + i * gap, self.decimals)
            qa = min(base_s, sell_cap, self.max_qty)
            if qa > 0 and pa > 0 and slots > 0:
                orders.append({"side": "sell", "type": "limit", "price": float(pa), "qty": int(qa)})
                sell_cap -= qa
                slots -= 1

        return orders[: self.max_orders]
