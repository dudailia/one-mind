# Strategy: Trades mean reversion toward a recency-weighted VWAP of recent trades, sizing the target position by the normalized deviation of mid from VWAP, using market orders for large or stale gaps and skewed passive quotes to stay continuously active.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.last_pos = 0
        self.idle = 0
        self.z_s = 0.0
        self.half_life = 25.0
        self.base_quote = 3
        self.last_px = None

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def on_tick(self, obs: dict) -> list:
        try:
            return self._logic(obs)
        except Exception:
            return []

    def _logic(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0))
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        prices = np.asarray(obs.get("trade_prices", []) or [], dtype=float)
        svols = np.asarray(obs.get("trade_volumes", []) or [], dtype=float)
        n = min(len(prices), len(svols))
        prices = prices[-n:] if n > 0 else prices[:0]
        svols = svols[-n:] if n > 0 else svols[:0]
        if n > 0:
            ok = np.isfinite(prices) & np.isfinite(svols)
            prices = prices[ok]
            svols = svols[ok]
            n = len(prices)

        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []
        bb = obs.get("best_bid", None)
        ba = obs.get("best_ask", None)
        try:
            bb = float(bb)
        except Exception:
            bb = float("nan")
        try:
            ba = float(ba)
        except Exception:
            ba = float("nan")
        if not math.isfinite(bb) and bids:
            bb = float(bids[0][0])
        if not math.isfinite(ba) and asks:
            ba = float(asks[0][0])

        mid = obs.get("mid", float("nan"))
        try:
            mid = float(mid)
        except Exception:
            mid = float("nan")
        if not math.isfinite(mid):
            if math.isfinite(bb) and math.isfinite(ba):
                mid = 0.5 * (bb + ba)
            elif n > 0:
                mid = float(prices[-1])
            elif self.last_px is not None:
                mid = self.last_px
            else:
                return []
        self.last_px = mid
        if not math.isfinite(bb):
            bb = mid - tick
        if not math.isfinite(ba):
            ba = mid + tick
        if ba <= bb:
            ba = bb + tick
        spread = ba - bb

        # --- VWAP and dispersion ---
        z = 0.0
        imb = 0.0
        if n >= 5:
            vols = np.abs(svols)
            if vols.sum() <= 0:
                vols = np.ones(n)
            ages = np.arange(n - 1, -1, -1, dtype=float)
            decay = np.power(0.5, ages / self.half_life)
            w = vols * decay
            sw = w.sum()
            if sw > 0:
                vwap = float((w * prices).sum() / sw)
                var = float((w * (prices - vwap) ** 2).sum() / sw)
                sigma = max(math.sqrt(max(var, 0.0)), 2.0 * tick, 0.5 * spread)
                z = (mid - vwap) / sigma
            k = min(10, n)
            rec = svols[-k:]
            tot = np.abs(rec).sum()
            if tot > 0:
                imb = float(rec.sum() / tot)
        z = max(-5.0, min(5.0, z))
        self.z_s = 0.6 * self.z_s + 0.4 * z
        zz = self.z_s

        # --- target position ---
        damp = 1.0
        if imb * zz > 0 and abs(imb) > 0.6:
            damp = 0.5  # strong flow pushing away from VWAP: lean less
        if abs(zz) < 0.25:
            target = int(pos * 0.7)  # near VWAP: gradually flatten
        else:
            target = int(round(-self.max_pos * math.tanh(zz / 1.5) * damp))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        orders = []
        mkt_buy = 0
        mkt_sell = 0

        # --- aggressive leg ---
        q = 0
        if abs(diff) >= 8 and abs(zz) > 1.0:
            q = min(abs(diff), self.max_q)
        elif self.idle >= 2 and diff != 0:
            q = min(abs(diff), 5)
        if q > 0:
            if diff > 0:
                q = min(q, self.max_pos - pos)
                if q > 0:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
                    mkt_buy = q
            else:
                q = min(q, self.max_pos + pos)
                if q > 0:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                    mkt_sell = q
        elif self.idle >= 2 and diff == 0:
            # keep active: nudge in the reversion direction, else toward flat
            if zz < 0 or (zz == 0 and pos < 0):
                d = 1
            elif zz > 0 or pos > 0:
                d = -1
            else:
                d = 1 if np.random.rand() < 0.5 else -1
            if d > 0 and pos + 2 <= self.max_pos:
                orders.append({"side": "buy", "type": "market", "qty": 2})
                mkt_buy = 2
            elif d < 0 and pos - 2 >= -self.max_pos:
                orders.append({"side": "sell", "type": "market", "qty": 2})
                mkt_sell = 2

        rem = diff - mkt_buy + mkt_sell

        # --- passive skewed quotes ---
        bid_qty = max(0, self.base_quote + rem)
        ask_qty = max(0, self.base_quote - rem)
        bid_qty = min(bid_qty, max(0, self.max_pos - pos - mkt_buy), 2 * self.max_q)
        ask_qty = min(ask_qty, max(0, self.max_pos + pos - mkt_sell), 2 * self.max_q)

        if spread > 1.5 * tick:
            bpx = bb + tick if rem > 0 else bb
            apx = ba - tick if rem < 0 else ba
        else:
            bpx, apx = bb, ba
        bpx = self._rp(bpx)
        apx = self._rp(apx)
        if bpx >= ba:
            bpx = self._rp(ba - tick)
        if apx <= bb:
            apx = self._rp(bb + tick)
        if apx <= bpx:
            apx = self._rp(bpx + tick)

        while bid_qty > 0 and len(orders) < self.max_orders:
            qq = min(bid_qty, self.max_q)
            orders.append({"side": "buy", "type": "limit", "price": bpx, "qty": int(qq)})
            bid_qty -= qq
        while ask_qty > 0 and len(orders) < self.max_orders:
            qq = min(ask_qty, self.max_q)
            orders.append({"side": "sell", "type": "limit", "price": apx, "qty": int(qq)})
            ask_qty -= qq

        return orders[: self.max_orders]
