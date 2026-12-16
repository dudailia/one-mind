# Strategy: Skewed market maker that quotes around an imbalance- and flow-adjusted microprice, leans quotes against inventory, and uses small market orders to cut risk and to avoid sitting idle.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.last_pos = None
        self.idle = 0
        self.ref_len = 300
        self.ref_buf = np.zeros(self.ref_len)
        self.ref_n = 0
        self.ref_i = 0
        self.ref_sum = 0.0
        self.last_mid = None
        self.vol_ema = None
        self.entry_mid = None

    # ---------- helpers ----------
    def _rdown(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, 2)

    def _rup(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, 2)

    def _valid(self, x):
        try:
            return x is not None and math.isfinite(float(x)) and float(x) > 0
        except Exception:
            return False

    def _update_ref(self, px):
        if self.ref_n < self.ref_len:
            self.ref_buf[self.ref_i] = px
            self.ref_sum += px
            self.ref_n += 1
        else:
            self.ref_sum += px - self.ref_buf[self.ref_i]
            self.ref_buf[self.ref_i] = px
        self.ref_i = (self.ref_i + 1) % self.ref_len
        return self.ref_sum / max(1, self.ref_n)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    # ---------- main logic ----------
    def _run(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0))
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        if not self._valid(mid):
            if self._valid(bb) and self._valid(ba):
                mid = 0.5 * (float(bb) + float(ba))
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        mid = float(mid)
        if not self._valid(bb):
            bb = mid - tick
        if not self._valid(ba):
            ba = mid + tick
        bb = float(bb)
        ba = float(ba)
        if ba <= bb:
            bb = self._rdown(mid - tick / 2)
            ba = bb + tick
        spread = max(tick, ba - bb)

        # idle tracking
        if self.last_pos is not None and pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        if pos == 0:
            self.entry_mid = None
        elif self.last_pos is None or (self.last_pos == 0) or (np.sign(pos) != np.sign(self.last_pos)):
            self.entry_mid = mid
        self.last_pos = pos

        # reference price estimate for band
        tp = obs.get("trade_prices") or []
        ref_px = float(tp[-1]) if len(tp) > 0 and self._valid(tp[-1]) else mid
        ref = self._update_ref(ref_px)
        band_lo = ref * 0.952
        band_hi = ref * 1.048

        # volatility estimate
        if self.last_mid is not None:
            r = abs(mid - self.last_mid)
            self.vol_ema = r if self.vol_ema is None else 0.97 * self.vol_ema + 0.03 * r
        self.last_mid = mid
        vol = self.vol_ema if self.vol_ema is not None else spread / 2

        # book imbalance
        bq1 = float(bids[0][1]) if len(bids) > 0 else 1.0
        aq1 = float(asks[0][1]) if len(asks) > 0 else 1.0
        bq = sum(float(q) * w for (_, q), w in zip(bids[:3], (1.0, 0.6, 0.3)))
        aq = sum(float(q) * w for (_, q), w in zip(asks[:3], (1.0, 0.6, 0.3)))
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0
        if bq1 + aq1 > 0:
            micro = (bb * aq1 + ba * bq1) / (bq1 + aq1)
        else:
            micro = mid

        # trade flow
        tv = obs.get("trade_volumes") or []
        recent = [float(v) for v in tv[-15:]]
        if recent:
            w = np.linspace(0.3, 1.0, len(recent))
            num = float(np.dot(w, recent))
            den = float(np.dot(w, np.abs(recent)))
            flow = num / den if den > 0 else 0.0
        else:
            flow = 0.0

        signal = 0.5 * imb + 0.5 * flow  # in [-1, 1]
        inv = pos / float(self.max_pos)

        fair = micro + signal * 0.35 * spread
        fair -= inv * (0.8 * spread + 2.0 * vol)

        half = max(tick, 0.5 * spread - tick)
        bid_px = self._rdown(fair - half)
        ask_px = self._rup(fair + half)
        bid_px = min(bid_px, self._rdown(ba - tick))
        ask_px = max(ask_px, self._rup(bb + tick))
        if ask_px <= bid_px:
            ask_px = round(bid_px + tick, 2)

        orders = []
        mq = self.max_qty

        # risk control: hard inventory reduction / stop
        stop_hit = False
        if self.entry_mid is not None and pos != 0:
            adverse = (self.entry_mid - mid) if pos > 0 else (mid - self.entry_mid)
            if adverse > max(8 * spread, 12 * vol) and abs(pos) > 0.3 * self.max_pos:
                stop_hit = True
        if abs(pos) >= 0.8 * self.max_pos or stop_hit:
            q = min(mq, abs(pos))
            if q > 0:
                orders.append({"side": "sell" if pos > 0 else "buy", "type": "market", "qty": int(q)})
                pos_after = pos - q if pos > 0 else pos + q
            else:
                pos_after = pos
        else:
            pos_after = pos

        # activity: force a small trade if idle
        if not orders and self.idle >= 2:
            if abs(pos) > 0.25 * self.max_pos:
                side = "sell" if pos > 0 else "buy"
            elif abs(signal) > 0.1:
                side = "buy" if signal > 0 else "sell"
            else:
                side = "buy" if np.random.rand() < 0.5 - 0.5 * inv else "sell"
            q = 2
            orders.append({"side": side, "type": "market", "qty": q})
            pos_after = pos + q if side == "buy" else pos - q

        # passive quotes, two levels each side, sized by inventory room
        room_buy = max(0, self.max_pos - pos_after)
        room_sell = max(0, self.max_pos + pos_after)
        buy_scale = max(0.0, 1.0 - max(0.0, inv) * 0.9)
        sell_scale = max(0.0, 1.0 + min(0.0, inv) * 0.9)

        levels = [(0, 1.0), (1, 0.6), (3, 0.6)]
        for k, frac in levels:
            if len(orders) >= self.max_orders - 1:
                break
            bq_ = int(min(mq, room_buy, max(1, round(mq * frac * buy_scale))))
            if bq_ > 0:
                p = round(bid_px - k * tick, 2)
                p = min(max(p, self._rup(band_lo)), self._rdown(band_hi))
                orders.append({"side": "buy", "type": "limit", "price": p, "qty": bq_})
                room_buy -= bq_
            aq_ = int(min(mq, room_sell, max(1, round(mq * frac * sell_scale))))
            if aq_ > 0 and len(orders) < self.max_orders:
                p = round(ask_px + k * tick, 2)
                p = min(max(p, self._rup(band_lo)), self._rdown(band_hi))
                orders.append({"side": "sell", "type": "limit", "price": p, "qty": aq_})
                room_sell -= aq_

        return orders[: self.max_orders]
