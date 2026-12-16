# Strategy: Regime-adaptive order-flow-imbalance trader that measures queue changes at the touch between steps (Cont-style OFI), smooths them over a medium horizon, and follows or fades that flow depending on the recent lag-1 autocorrelation of mid-price changes, working its target inventory with joined passive quotes and occasional market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_bid = None
        self.prev_ask = None
        self.prev_bid_q = 0.0
        self.prev_ask_q = 0.0

        self.ofi_ema = 0.0
        self.ofi_abs_ema = 1.0
        self.alpha_ofi = 1.0 - math.exp(-math.log(2) / 15.0)
        self.alpha_abs = 1.0 - math.exp(-math.log(2) / 60.0)

        self.mids = []
        self.ac_window = 80
        self.ref_ema = None
        self.alpha_ref = 2.0 / (300.0 + 1.0)

        self.last_pos = 0
        self.idle = 0
        self.target = 0

    def _clip_qty(self, q):
        return int(max(0, min(self.max_qty, q)))

    def _autocorr(self):
        n = len(self.mids)
        if n < 25:
            return 0.0
        m = np.asarray(self.mids[-(self.ac_window + 1):], dtype=float)
        r = np.diff(m)
        if r.size < 10:
            return 0.0
        a = r[:-1] - r[:-1].mean()
        b = r[1:] - r[1:].mean()
        den = math.sqrt(float(np.dot(a, a)) * float(np.dot(b, b)))
        if den <= 1e-12:
            return 0.0
        return float(np.dot(a, b)) / den

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        orders = []
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        mid = float(obs.get("mid", 0.0) or 0.0)
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)

        # Track own activity
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        if mid <= 0 or not math.isfinite(mid):
            return []
        self.mids.append(mid)
        if len(self.mids) > 400:
            self.mids = self.mids[-200:]

        tp = obs.get("trade_prices") or []
        if tp:
            last_tp = float(tp[-1])
            if self.ref_ema is None:
                self.ref_ema = float(np.mean(tp))
            else:
                self.ref_ema += self.alpha_ref * (last_tp - self.ref_ema)
        ref = self.ref_ema if self.ref_ema is not None else mid

        bid_q = float(bids[0][1]) if bids else 0.0
        ask_q = float(asks[0][1]) if asks else 0.0
        if best_bid <= 0 and bids:
            best_bid = float(bids[0][0])
        if best_ask <= 0 and asks:
            best_ask = float(asks[0][0])

        # Order-flow imbalance from touch queue changes
        e = 0.0
        if self.prev_bid is not None and best_bid > 0 and best_ask > 0:
            if best_bid >= self.prev_bid - 1e-9:
                e += bid_q
            if best_bid <= self.prev_bid + 1e-9:
                e -= self.prev_bid_q
            if best_ask <= self.prev_ask + 1e-9:
                e -= ask_q
            if best_ask >= self.prev_ask - 1e-9:
                e += self.prev_ask_q
        if best_bid > 0 and best_ask > 0:
            self.prev_bid, self.prev_ask = best_bid, best_ask
            self.prev_bid_q, self.prev_ask_q = bid_q, ask_q

        self.ofi_ema += self.alpha_ofi * (e - self.ofi_ema)
        self.ofi_abs_ema += self.alpha_abs * (abs(e) - self.ofi_abs_ema)
        scale = max(self.ofi_abs_ema, 1e-6)
        # normalized smoothed flow (EMA of noise shrinks ~ sqrt of window)
        z = self.ofi_ema / (scale * 0.35)
        z = max(-3.0, min(3.0, z))

        # Regime: positive autocorr -> follow flow, negative -> fade it
        ac = self._autocorr()
        regime = max(-1.0, min(1.5, 0.6 + 4.0 * ac))
        signal = math.tanh(0.6 * z) * regime

        raw_target = signal * 0.8 * self.max_pos
        # Lean down near the price band edges to avoid trapped inventory
        dev = (mid - ref) / ref if ref > 0 else 0.0
        if abs(dev) > 0.035:
            raw_target *= 0.5
        tgt = int(round(raw_target / 5.0)) * 5
        tgt = max(-self.max_pos, min(self.max_pos, tgt))
        self.target = tgt

        gap = tgt - pos
        tick = self.tick
        have_book = best_bid > 0 and best_ask > 0 and best_ask > best_bid
        band_ok = abs(dev) < 0.045

        used_market = False
        if abs(gap) >= 15 and band_ok:
            q = self._clip_qty(abs(gap) // 2 if abs(gap) < 30 else self.max_qty)
            if q > 0:
                orders.append({"side": "buy" if gap > 0 else "sell",
                               "type": "market", "qty": q})
                used_market = True
                gap -= q if gap > 0 else -q

        if have_book and gap != 0 and not used_market:
            q = self._clip_qty(abs(gap))
            spread = best_ask - best_bid
            if gap > 0:
                px = best_bid + tick if spread > 2.5 * tick else best_bid
                orders.append({"side": "buy", "type": "limit",
                               "price": round(px, 2), "qty": q})
            else:
                px = best_ask - tick if spread > 2.5 * tick else best_ask
                orders.append({"side": "sell", "type": "limit",
                               "price": round(px, 2), "qty": q})

        # Light two-sided presence behind the touch to collect fills
        if have_book and len(orders) < self.max_orders - 2:
            if pos < self.max_pos - 3:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(best_bid - tick, 2), "qty": 2})
            if pos > -self.max_pos + 3:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(best_ask + tick, 2), "qty": 2})

        # Anti-idle: force a small trade after 2 quiet steps
        if self.idle >= 2 and not used_market:
            if tgt != pos:
                side = "buy" if tgt > pos else "sell"
            else:
                if pos >= self.max_pos - 2:
                    side = "sell"
                elif pos <= -self.max_pos + 2:
                    side = "buy"
                else:
                    side = "buy" if signal >= 0 else "sell"
            orders.append({"side": side, "type": "market",
                           "qty": int(2 + (obs.get("step", 0) % 2))})

        return orders[: self.max_orders]
