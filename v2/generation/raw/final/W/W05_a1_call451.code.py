# Strategy: Order-flow-imbalance (Cont-style queue-change) momentum trader that integrates multi-level changes in best-quote queue sizes over a short rolling window, z-scores the integrated flow against its own running dispersion, and steers toward a tanh-shaped target position using marketable orders for large gaps and joined-best passive orders for small gaps.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.prev_bids = None
        self.prev_asks = None
        self.window = 8
        self.ofi_hist = []
        self.var_ofi = None
        self.level_w = [1.0, 0.6, 0.35]
        self.last_pos = 0
        self.idle = 0
        self.ema_spread = None

    def _level_ofi(self, pb, pbq, ca_b, cbq, pa, paq, ca_a, caq):
        e = 0.0
        if ca_b >= pb:
            e += cbq
        if ca_b <= pb:
            e -= pbq
        if ca_a <= pa:
            e -= caq
        if ca_a >= pa:
            e += paq
        return e

    def _compute_ofi(self, bids, asks):
        if self.prev_bids is None or not bids or not asks or not self.prev_bids or not self.prev_asks:
            return 0.0
        n = min(len(self.level_w), len(bids), len(asks), len(self.prev_bids), len(self.prev_asks))
        tot = 0.0
        for i in range(n):
            pb, pbq = self.prev_bids[i]
            pa, paq = self.prev_asks[i]
            cb, cbq = bids[i]
            ca, caq = asks[i]
            tot += self.level_w[i] * self._level_ofi(
                float(pb), float(pbq), float(cb), float(cbq),
                float(pa), float(paq), float(ca), float(caq))
        return tot

    def _clip_qty(self, q):
        return int(max(0, min(self.max_qty, q)))

    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            bids = [(float(p), float(q)) for p, q in (obs.get("bids") or [])]
            asks = [(float(p), float(q)) for p, q in (obs.get("asks") or [])]
            pos = int(obs.get("position", 0))
            best_bid = float(obs.get("best_bid", 0.0) or 0.0)
            best_ask = float(obs.get("best_ask", 0.0) or 0.0)
            spread = float(obs.get("spread", best_ask - best_bid) or 0.0)

            if pos != self.last_pos:
                self.idle = 0
            else:
                self.idle += 1
            self.last_pos = pos

            ofi = self._compute_ofi(bids, asks)
            self.prev_bids = bids[:3] if bids else self.prev_bids
            self.prev_asks = asks[:3] if asks else self.prev_asks

            self.ofi_hist.append(ofi)
            if len(self.ofi_hist) > self.window:
                self.ofi_hist.pop(0)
            integ = float(sum(self.ofi_hist))

            if self.var_ofi is None:
                self.var_ofi = max(integ * integ, 1.0)
            else:
                self.var_ofi = 0.97 * self.var_ofi + 0.03 * integ * integ
            sd = math.sqrt(max(self.var_ofi, 1e-9))
            z = integ / sd if sd > 0 else 0.0
            z = max(-4.0, min(4.0, z))

            if spread > 0:
                self.ema_spread = spread if self.ema_spread is None else 0.95 * self.ema_spread + 0.05 * spread
            # Wide spread relative to normal -> flow signal less reliable, damp it
            damp = 1.0
            if self.ema_spread and spread > 0:
                damp = max(0.4, min(1.0, self.ema_spread / spread))

            target = 0.85 * self.max_pos * math.tanh(z / 1.6) * damp
            target = int(round(max(-self.max_pos, min(self.max_pos, target))))

            gap = target - pos

            if not bids or not asks or best_bid <= 0 or best_ask <= 0:
                # One-sided book: only use market orders to reduce gap a bit
                if abs(gap) >= 3:
                    q = self._clip_qty(abs(gap) // 2)
                    if q > 0:
                        orders.append({"side": "buy" if gap > 0 else "sell", "type": "market", "qty": q})
                return orders

            n_left = self.max_orders
            if abs(gap) >= 6 or (abs(gap) >= 2 and self.idle >= 2):
                # Aggressive: take liquidity, sized by gap, split into chunks
                remaining = abs(gap) if abs(gap) < 6 else int(math.ceil(abs(gap) * 0.6))
                side = "buy" if gap > 0 else "sell"
                while remaining > 0 and n_left > 1:
                    q = self._clip_qty(remaining)
                    if q <= 0:
                        break
                    orders.append({"side": side, "type": "market", "qty": q})
                    remaining -= q
                    n_left -= 1
                # passive residual on the same side
                resid = abs(gap) - sum(o["qty"] for o in orders)
                if resid > 0 and n_left > 0:
                    px = best_bid if side == "buy" else best_ask
                    orders.append({"side": side, "type": "limit", "price": round(px, 2),
                                   "qty": self._clip_qty(resid)})
            elif abs(gap) >= 1:
                # Small gap: join/improve best on the needed side
                side = "buy" if gap > 0 else "sell"
                if side == "buy":
                    px = best_bid + (self.tick if spread > 1.5 * self.tick else 0.0)
                    px = min(px, best_ask - self.tick) if spread > self.tick else best_bid
                else:
                    px = best_ask - (self.tick if spread > 1.5 * self.tick else 0.0)
                    px = max(px, best_bid + self.tick) if spread > self.tick else best_ask
                orders.append({"side": side, "type": "limit", "price": round(px, 2),
                               "qty": self._clip_qty(abs(gap))})
            else:
                # On target: small two-sided passive quotes skewed by flow sign to stay active
                qb = 2 if z >= 0 else 1
                qa = 2 if z <= 0 else 1
                if pos + qb <= self.max_pos:
                    orders.append({"side": "buy", "type": "limit", "price": round(best_bid, 2), "qty": qb})
                if pos - qa >= -self.max_pos:
                    orders.append({"side": "sell", "type": "limit", "price": round(best_ask, 2), "qty": qa})

            # Final safety: drop zero-qty orders and respect order count
            orders = [o for o in orders if o.get("qty", 0) > 0][: self.max_orders]
        except Exception:
            return []
        return orders
