import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01) or 0.01)
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = max(1, int(params.get("max_order_qty", 10)))
        self.max_orders = max(1, int(params.get("max_orders_per_tick", 10)))

        # Market state estimates
        self.last_mid = None
        self.var = None
        self.ret_hist = []
        self.last_ret = 0.0
        self.ac = 0.0

        # Fill tracking / adverse-selection adaptation
        self.last_pos = 0
        self.last_cash = None
        self.pending = []           # [due_step, sign, price, qty]
        self.markout = 0.0          # EWMA markout in ticks per fill
        self.markout_horizon = 10

        self.book_w = [1.0, 0.6, 0.4, 0.25, 0.15]

    # ------------------------------------------------------------------ utils
    @staticmethod
    def _ok(x):
        try:
            x = float(x)
        except Exception:
            return False
        return math.isfinite(x) and x > 0

    def _floor_tick(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, 8)

    def _ceil_tick(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, 8)

    # -------------------------------------------------------------- interface
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    # ------------------------------------------------------------------- core
    def _tick(self, obs):
        tick = self.tick
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        tp = obs.get("trade_prices") or []
        tv = obs.get("trade_volumes") or []

        # ---------------- best prices / mid (robust to missing data)
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._ok(bb):
            bb = float(bids[0][0]) if bids and self._ok(bids[0][0]) else None
        if not self._ok(ba):
            ba = float(asks[0][0]) if asks and self._ok(asks[0][0]) else None
        mid = obs.get("mid")
        if not self._ok(mid):
            if bb is not None and ba is not None:
                mid = 0.5 * (float(bb) + float(ba))
            elif tp and self._ok(tp[-1]):
                mid = float(tp[-1])
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        mid = float(mid)
        bb = float(bb) if bb is not None else mid - tick
        ba = float(ba) if ba is not None else mid + tick
        if ba <= bb:
            ba = bb + tick
        spread = max(tick, ba - bb)

        # ---------------- fill inference & markout tracking
        if self.last_cash is not None:
            dpos = pos - self.last_pos
            dcash = cash - self.last_cash
            if dpos != 0:
                px = -dcash / dpos
                if not (math.isfinite(px) and abs(px - mid) < 20 * spread + 50 * tick):
                    px = mid
                sgn = 1 if dpos > 0 else -1
                self.pending.append([step + self.markout_horizon, sgn, px, abs(dpos)])
                if len(self.pending) > 300:
                    self.pending = self.pending[-300:]
        if self.pending:
            keep = []
            for item in self.pending:
                if step >= item[0]:
                    mk = item[1] * (mid - item[2]) / tick
                    mk = max(-20.0, min(20.0, mk))
                    a = min(0.25, 0.03 * item[3])
                    self.markout = (1 - a) * self.markout + a * mk
                else:
                    keep.append(item)
            self.pending = keep
        self.last_pos = pos
        self.last_cash = cash

        # ---------------- volatility and return autocorrelation
        if self.last_mid is not None:
            r = mid - self.last_mid
            self.last_ret = r
            if self.var is None:
                self.var = r * r if r != 0 else tick * tick
            else:
                self.var = 0.95 * self.var + 0.05 * r * r
            self.ret_hist.append(r)
            if len(self.ret_hist) > 300:
                self.ret_hist = self.ret_hist[-300:]
            n = len(self.ret_hist)
            if n >= 50 and step % 5 == 0:
                x = np.asarray(self.ret_hist, dtype=float)
                a_, b_ = x[:-1], x[1:]
                den = math.sqrt(float(np.dot(a_, a_)) * float(np.dot(b_, b_)))
                ac = float(np.dot(a_, b_)) / den if den > 0 else 0.0
                ac = max(-0.5, min(0.5, ac)) * min(1.0, n / 200.0)
                self.ac = ac
        self.last_mid = mid
        sigma = math.sqrt(self.var) if self.var else tick
        sigma = max(0.5 * tick, min(sigma, 20 * spread))

        # ---------------- signals
        # Microprice from top of book
        bq0 = float(bids[0][1]) if bids else 0.0
        aq0 = float(asks[0][1]) if asks else 0.0
        if bq0 + aq0 > 0:
            micro = (bb * aq0 + ba * bq0) / (bq0 + aq0)
        else:
            micro = mid

        # Depth imbalance over several levels
        B = 0.0
        A = 0.0
        for i, lvl in enumerate(bids[:5]):
            B += self.book_w[i] * max(0.0, float(lvl[1]))
        for i, lvl in enumerate(asks[:5]):
            A += self.book_w[i] * max(0.0, float(lvl[1]))
        imb = (B - A) / (B + A) if (B + A) > 0 else 0.0

        # Signed trade flow, recency-weighted
        flow = 0.0
        m = len(tv)
        if m > 0:
            v = np.asarray(tv, dtype=float)
            w = np.exp(-(m - 1 - np.arange(m)) / 10.0)
            den = float(np.sum(w * np.abs(v)))
            if den > 0:
                flow = float(np.sum(w * v)) / den

        # Momentum / mean-reversion prediction
        pred = self.ac * self.last_ret
        pred = max(-spread, min(spread, pred))

        fair = micro + 0.15 * imb * spread + 0.20 * flow * spread + pred
        fair = max(mid - spread, min(mid + spread, fair))

        # ---------------- quote width (adapts to adverse selection)
        widen = max(0.8, min(2.5, 1.0 - 0.15 * self.markout))
        if spread <= 3 * tick + 1e-9:
            h_base = 0.5 * spread
        else:
            h_base = max(1.5 * tick, 0.35 * spread)
        h = max(tick, widen * max(h_base, 0.8 * sigma))

        # ---------------- inventory skew
        q = pos / float(self.max_pos) if self.max_pos > 0 else 0.0
        skew = (q + 0.5 * q ** 3) * (h + 1.5 * sigma)
        r_price = fair - skew

        bid_px = self._floor_tick(r_price - h)
        ask_px = self._ceil_tick(r_price + h)
        bid_px = min(bid_px, self._floor_tick(ba - tick))
        ask_px = max(ask_px, self._ceil_tick(bb + tick))

        orders = []

        # ---------------- emergency inventory reduction with market orders
        mkt_buy = 0
        mkt_sell = 0
        if abs(q) >= 0.85 and pos != 0:
            sgn = 1 if pos > 0 else -1
            edge = (fair - mid) * sgn
            if edge < -0.25 * spread or abs(q) >= 0.98:
                target = int(0.7 * self.max_pos)
                qty = min(self.max_qty, abs(pos) - target)
                if qty > 0:
                    if pos > 0:
                        orders.append({"side": "sell", "type": "market", "qty": int(qty)})
                        mkt_sell = qty
                    else:
                        orders.append({"side": "buy", "type": "market", "qty": int(qty)})
                        mkt_buy = qty

        # ---------------- layered passive quotes
        slots = self.max_orders - len(orders)
        per_side = max(1, min(4, slots // 2))
        lvl_step = int(max(1, min(5, round(sigma / tick)))) * tick

        buy_cap = max(0, self.max_pos - pos - mkt_buy)
        sell_cap = max(0, self.max_pos + pos - mkt_sell)
        fb = max(0.0, min(1.0, 1.0 - q))
        fs = max(0.0, min(1.0, 1.0 + q))
        decay = [1.0, 1.0, 0.8, 0.6]

        buys = []
        rem = buy_cap
        for i in range(per_side):
            if rem <= 0:
                break
            sz = int(round(self.max_qty * fb * decay[i]))
            sz = min(max(sz, 1 if fb > 0 else 0), rem, self.max_qty)
            px = round(bid_px - i * lvl_step, 8)
            if sz > 0 and px > 0:
                buys.append({"side": "buy", "type": "limit", "price": px, "qty": int(sz)})
                rem -= sz

        sells = []
        rem = sell_cap
        for i in range(per_side):
            if rem <= 0:
                break
            sz = int(round(self.max_qty * fs * decay[i]))
            sz = min(max(sz, 1 if fs > 0 else 0), rem, self.max_qty)
            px = round(ask_px + i * lvl_step, 8)
            if sz > 0 and px > 0:
                sells.append({"side": "sell", "type": "limit", "price": px, "qty": int(sz)})
                rem -= sz

        # Interleave so the best levels survive any order-count truncation
        for i in range(max(len(buys), len(sells))):
            if i < len(buys):
                orders.append(buys[i])
            if i < len(sells):
                orders.append(sells[i])

        return orders[: self.max_orders]
