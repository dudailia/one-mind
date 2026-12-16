# Strategy: Inventory-skewed market maker that quotes layered bids and asks around a microprice/flow-adjusted fair value, shifts and resizes quotes against its inventory, and uses small market orders to shed excess inventory or break idle streaks.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.last_pos = 0
        self.idle = 0
        self.prev_mid = None
        self.var = None
        self.flow_ema = 0.0

    def _floor_tick(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, 2)

    def _ceil_tick(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, 2)

    @staticmethod
    def _ok(x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    def on_tick(self, obs: dict) -> list:
        tick = self.tick
        pos = int(obs.get("position", 0) or 0)

        # ---- idle tracking ----
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # ---- prices ----
        mid = obs.get("mid")
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        trades = list(obs.get("trade_prices") or [])
        vols = list(obs.get("trade_volumes") or [])
        if not self._ok(mid):
            if self._ok(bb) and self._ok(ba):
                mid = 0.5 * (bb + ba)
            elif trades:
                mid = float(trades[-1])
            else:
                return []
        if not self._ok(bb):
            bb = mid - tick
        if not self._ok(ba):
            ba = mid + tick
        if ba <= bb:
            ba = bb + tick
        spread = max(tick, ba - bb)

        # ---- volatility (EWMA of mid changes) ----
        if self.prev_mid is not None:
            d = mid - self.prev_mid
            if self.var is None:
                self.var = d * d
            else:
                self.var = 0.94 * self.var + 0.06 * d * d
        self.prev_mid = mid
        sigma = math.sqrt(self.var) if self.var is not None else tick
        sigma = max(sigma, tick)

        # ---- book imbalance ----
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bq = 0.0
        aq = 0.0
        for i, lv in enumerate(bids[:3]):
            try:
                bq += float(lv[1]) / (1.0 + i)
            except Exception:
                pass
        for i, lv in enumerate(asks[:3]):
            try:
                aq += float(lv[1]) / (1.0 + i)
            except Exception:
                pass
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        # ---- trade flow ----
        flow = 0.0
        if vols:
            recent = np.asarray(vols[-15:], dtype=float)
            tot = np.sum(np.abs(recent))
            if tot > 0:
                flow = float(np.sum(recent) / tot)
        self.flow_ema = 0.7 * self.flow_ema + 0.3 * flow

        # ---- fair value and reservation price ----
        half_sp = 0.5 * spread
        fair = mid + 0.4 * imb * half_sp + 0.3 * self.flow_ema * half_sp
        inv = pos / float(self.max_pos)
        skew_k = max(2.0 * tick, 1.5 * sigma + 0.6 * spread)
        reservation = fair - inv * skew_k

        # quote half-width: tight enough to get filled, wider when volatile
        half = max(tick, 0.4 * spread, 0.8 * sigma)

        bid_px = self._floor_tick(reservation - half)
        ask_px = self._ceil_tick(reservation + half)
        # never cross the book with passive quotes
        bid_px = min(bid_px, self._floor_tick(ba - tick))
        ask_px = max(ask_px, self._ceil_tick(bb + tick))
        # if spread is wide, step inside to gain priority (unless inventory says otherwise)
        if spread >= 3 * tick:
            if inv < 0.5:
                bid_px = max(bid_px, self._floor_tick(bb + tick))
            if inv > -0.5:
                ask_px = min(ask_px, self._ceil_tick(ba - tick))
        if ask_px <= bid_px:
            ask_px = round(bid_px + tick, 2)

        # ---- price band ----
        ref = float(np.mean(trades)) if trades else mid
        lo = self._ceil_tick(ref * 0.955)
        hi = self._floor_tick(ref * 1.045)

        orders = []
        buy_cap = max(0, self.max_pos - pos)
        sell_cap = max(0, self.max_pos + pos)

        # ---- market orders: inventory shedding / anti-idle ----
        mkt_side = None
        mkt_qty = 0
        if abs(inv) > 0.6:
            mkt_qty = min(self.max_qty, int(abs(pos) - 0.5 * self.max_pos))
            mkt_side = "sell" if pos > 0 else "buy"
        elif self.idle >= 1:
            if abs(pos) > 8:
                mkt_side = "sell" if pos > 0 else "buy"
                mkt_qty = min(self.max_qty, max(2, abs(pos) // 4))
            else:
                sig = imb + self.flow_ema
                if abs(sig) < 0.05:
                    sig = np.random.choice([-1.0, 1.0])
                mkt_side = "buy" if sig > 0 else "sell"
                mkt_qty = 2
        if mkt_side == "buy":
            mkt_qty = min(mkt_qty, buy_cap)
        elif mkt_side == "sell":
            mkt_qty = min(mkt_qty, sell_cap)
        if mkt_side is not None and mkt_qty > 0:
            orders.append({"side": mkt_side, "type": "market", "qty": int(mkt_qty)})
            if mkt_side == "buy":
                buy_cap -= mkt_qty
                pos_after = pos + mkt_qty
            else:
                sell_cap -= mkt_qty
                pos_after = pos - mkt_qty
        else:
            pos_after = pos

        # ---- layered passive quotes with inventory-dependent sizing ----
        inv2 = pos_after / float(self.max_pos)
        base = 7.0
        bid_base = base * max(0.0, 1.0 - 1.3 * inv2)
        ask_base = base * max(0.0, 1.0 + 1.3 * inv2)
        spacing = max(tick, self._floor_tick(0.8 * sigma) if sigma >= tick else tick)
        layer_mult = [1.0, 0.7, 0.5, 0.35]

        slots = self.max_orders - len(orders)
        n_layers = min(len(layer_mult), max(0, slots // 2))
        for i in range(n_layers):
            # bid layer
            q = int(round(bid_base * layer_mult[i]))
            q = min(q, self.max_qty, buy_cap)
            if q > 0:
                p = round(bid_px - i * spacing, 2)
                p = min(max(p, lo), hi)
                p = min(p, self._floor_tick(ba - tick))
                if p > 0:
                    orders.append({"side": "buy", "type": "limit", "price": float(p), "qty": int(q)})
                    buy_cap -= q
            # ask layer
            q = int(round(ask_base * layer_mult[i]))
            q = min(q, self.max_qty, sell_cap)
            if q > 0:
                p = round(ask_px + i * spacing, 2)
                p = min(max(p, lo), hi)
                p = max(p, self._ceil_tick(bb + tick))
                if p > 0:
                    orders.append({"side": "sell", "type": "limit", "price": float(p), "qty": int(q)})
                    sell_cap -= q

        return orders[: self.max_orders]
