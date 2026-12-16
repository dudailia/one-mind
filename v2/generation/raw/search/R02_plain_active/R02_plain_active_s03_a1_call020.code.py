# Strategy: Inventory-skewed market maker that quotes around a microprice/order-flow fair value, takes liquidity on strong signals, and forces small inventory-reducing trades whenever it has been idle for two steps.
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
        self.flow_ema = 0.0
        self.ret_ema = 0.0
        self.vol_ema = None
        self.last_mid = None
        self.base_qty = 5
        self.soft_limit = int(0.6 * self.max_pos)

    def _round_down(self, p):
        return math.floor(p / self.tick + 1e-9) * self.tick

    def _round_up(self, p):
        return math.ceil(p / self.tick - 1e-9) * self.tick

    def _valid(self, x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        pos = int(obs.get("position", 0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        mid = obs.get("mid")
        tick = self.tick

        # Track activity
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        if not (self._valid(best_bid) and self._valid(best_ask)) or best_ask <= best_bid:
            # Degenerate book: just nudge inventory toward zero via market order if idle
            if self.idle >= 2 and pos != 0:
                side = "sell" if pos > 0 else "buy"
                return [{"side": side, "type": "market", "qty": min(2, abs(pos))}]
            return []

        if not self._valid(mid):
            mid = 0.5 * (best_bid + best_ask)
        spread = best_ask - best_bid

        # Volatility estimate
        if self.last_mid is not None:
            r = mid - self.last_mid
            self.ret_ema = 0.9 * self.ret_ema + 0.1 * r
            v = r * r
            self.vol_ema = v if self.vol_ema is None else 0.97 * self.vol_ema + 0.03 * v
        self.last_mid = mid
        vol = math.sqrt(self.vol_ema) if self.vol_ema else tick

        # Book imbalance (top levels, distance weighted)
        bq = 0.0
        aq = 0.0
        for i, lvl in enumerate(bids[:3]):
            bq += float(lvl[1]) / (1.0 + i)
        for i, lvl in enumerate(asks[:3]):
            aq += float(lvl[1]) / (1.0 + i)
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        # Microprice from top of book
        tb = float(bids[0][1]) if bids else 1.0
        ta = float(asks[0][1]) if asks else 1.0
        micro = (best_bid * ta + best_ask * tb) / (ta + tb) if (ta + tb) > 0 else mid

        # Recent trade flow
        vols = obs.get("trade_volumes") or []
        recent = vols[-10:]
        if recent:
            tot = sum(abs(float(v)) for v in recent)
            flow = sum(float(v) for v in recent) / tot if tot > 0 else 0.0
        else:
            flow = 0.0
        self.flow_ema = 0.8 * self.flow_ema + 0.2 * flow

        # Reference price for band
        tp = obs.get("trade_prices") or []
        ref = float(np.mean(tp)) if len(tp) > 0 else mid
        lo_band = ref * 0.955
        hi_band = ref * 1.045

        # Fair value
        signal = 0.35 * imb + 0.35 * self.flow_ema
        inv_frac = pos / float(self.max_pos)
        risk_unit = max(spread, 2 * tick, vol)
        fair = micro + signal * 0.5 * spread - inv_frac * 1.5 * risk_unit

        orders = []

        # Emergency inventory reduction near limits
        if abs(pos) >= int(0.85 * self.max_pos):
            side = "sell" if pos > 0 else "buy"
            orders.append({"side": side, "type": "market", "qty": min(self.max_qty, abs(pos) - self.soft_limit)})
            return orders

        # Aggressive taking on strong signals (only if inventory allows)
        took = False
        strong = signal
        if strong > 0.3 and pos < self.soft_limit and fair > best_ask:
            q = min(3, self.max_pos - pos)
            if q > 0:
                orders.append({"side": "buy", "type": "market", "qty": q})
                took = True
        elif strong < -0.3 and pos > -self.soft_limit and fair < best_bid:
            q = min(3, self.max_pos + pos)
            if q > 0:
                orders.append({"side": "sell", "type": "market", "qty": q})
                took = True

        # Forced activity: if idle for 2+ steps, trade a small amount
        if not took and self.idle >= 2:
            if pos > 0:
                side = "sell"
            elif pos < 0:
                side = "buy"
            else:
                side = "buy" if signal >= 0 else "sell"
            q = 1 if pos == 0 else min(2, abs(pos))
            orders.append({"side": side, "type": "market", "qty": q})
            took = True

        # Passive quotes
        half = max(tick, 0.25 * spread)
        bid_px = fair - half
        ask_px = fair + half
        # Stay passive: never cross
        bid_px = min(bid_px, best_ask - tick)
        ask_px = max(ask_px, best_bid + tick)
        # Improve inside the spread when wide, otherwise join best
        if spread > 2 * tick + 1e-9:
            bid_px = max(min(bid_px, best_bid + tick), best_bid - 2 * tick)
            ask_px = min(max(ask_px, best_ask - tick), best_ask + 2 * tick)
        else:
            bid_px = min(bid_px, best_bid)
            ask_px = max(ask_px, best_ask)
            bid_px = max(bid_px, best_bid - 2 * tick)
            ask_px = min(ask_px, best_ask + 2 * tick)

        bid_px = self._round_down(bid_px)
        ask_px = self._round_up(ask_px)
        if ask_px <= bid_px:
            ask_px = bid_px + tick

        # Band clamp
        bid_px = min(max(bid_px, self._round_up(lo_band)), self._round_down(hi_band))
        ask_px = max(min(ask_px, self._round_down(hi_band)), self._round_up(lo_band))

        # Size skew by inventory
        buy_q = int(round(self.base_qty * (1.0 - inv_frac)))
        sell_q = int(round(self.base_qty * (1.0 + inv_frac)))
        buy_q = max(0, min(self.max_qty, buy_q, self.max_pos - pos))
        sell_q = max(0, min(self.max_qty, sell_q, self.max_pos + pos))
        if pos >= self.soft_limit:
            buy_q = 0
        if pos <= -self.soft_limit:
            sell_q = 0

        if buy_q > 0 and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit", "price": round(bid_px, 2), "qty": buy_q})
        if sell_q > 0 and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit", "price": round(ask_px, 2), "qty": sell_q})

        return orders[: self.max_orders]
