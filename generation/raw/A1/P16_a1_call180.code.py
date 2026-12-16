import math
import numpy as np


class Strategy:
    """
    1987 Chicago options floor local: a premium seller who delta-hedges in the stock.

    Translation to a single-stock limit order book:
      - "Selling premium" = standing in the crowd making two-sided markets and
        collecting the edge (the spread) from paper flow. The width of the market
        is our "implied vol": priced off realized volatility plus a cushion.
      - "Delta" = our share inventory. Inside a band we carry it and lean our
        quotes to work it off. Outside the band we hedge immediately in the stock
        with market orders, the way a local hits the stock post rather than
        hoping for a fill.
      - "Short gamma" fear = when realized vol jumps relative to its normal level
        (the October '87 lesson), widen the market sharply, cut size, tighten the
        hedge band and get flat. Re-tighten only after things calm down.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.last_mid = None
        self.var_fast = None   # short-horizon realized variance (per step)
        self.var_slow = None   # "normal" realized variance (per step)
        self.n = 0
        self.crash_timer = 0
        self.last_trade_count = 0

    # ---------- helpers ----------
    def _round_down(self, p):
        return math.floor(p / self.tick + 1e-9) * self.tick

    def _round_up(self, p):
        return math.ceil(p / self.tick - 1e-9) * self.tick

    @staticmethod
    def _valid(x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        orders = []
        tick = self.tick

        pos = int(obs.get("position", 0) or 0)
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        mid = obs.get("mid")
        trades = obs.get("trade_prices") or []
        vols = obs.get("trade_volumes") or []

        if not self._valid(mid):
            if self._valid(best_bid) and self._valid(best_ask):
                mid = 0.5 * (best_bid + best_ask)
            elif trades:
                mid = float(trades[-1])
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return orders
        mid = float(mid)

        have_bid = self._valid(best_bid)
        have_ask = self._valid(best_ask)
        mkt_spread = (best_ask - best_bid) if (have_bid and have_ask) else 4 * tick
        if not math.isfinite(mkt_spread) or mkt_spread <= 0:
            mkt_spread = 2 * tick

        # ---------- realized vol: the floor trader's read of the tape ----------
        if self.last_mid is not None:
            r = mid - self.last_mid
            r2 = r * r
            if self.var_fast is None:
                floor_var = (mkt_spread * 0.5) ** 2
                self.var_fast = max(r2, floor_var)
                self.var_slow = max(r2, floor_var)
            else:
                sig_slow_prev = math.sqrt(self.var_slow)
                # Shock detector: a move far outside normal = the crowd is getting run over
                if self.n > 30 and sig_slow_prev > 0 and abs(r) > 5.0 * sig_slow_prev:
                    self.crash_timer = 25
                self.var_fast = 0.85 * self.var_fast + 0.15 * r2
                self.var_slow = 0.985 * self.var_slow + 0.015 * r2
        self.last_mid = mid
        self.n += 1
        if self.crash_timer > 0:
            self.crash_timer -= 1

        if self.var_fast is None:
            sig_fast = sig_slow = max(tick, 0.5 * mkt_spread)
        else:
            sig_fast = math.sqrt(max(self.var_fast, 1e-12))
            sig_slow = math.sqrt(max(self.var_slow, 1e-12))
        vol_ratio = sig_fast / sig_slow if sig_slow > 0 else 1.0

        # Regime: calm (sell premium), nervous, or crash (protect the book)
        if self.crash_timer > 0 or vol_ratio > 2.2:
            regime = 2
        elif vol_ratio > 1.4:
            regime = 1
        else:
            regime = 0

        # ---------- order flow read: who's paying in the pit ----------
        flow = 0.0
        if vols:
            recent = vols[-15:]
            tot = sum(abs(v) for v in recent)
            if tot > 0:
                flow = sum(recent) / tot  # -1..+1
        book_imb = 0.0
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        if bids and asks:
            bq = sum(q for _, q in bids[:2])
            aq = sum(q for _, q in asks[:2])
            if bq + aq > 0:
                book_imb = (bq - aq) / (bq + aq)

        # ---------- theoretical value ----------
        # Mild lean toward the side that is paying; a local doesn't stand in front of paper.
        fair = mid + (0.25 * flow + 0.15 * book_imb) * max(sig_fast, tick)

        # ---------- premium (half-width) priced off vol ----------
        vol_edge = 1.2 * sig_fast + 0.5 * sig_slow
        half_w = max(tick, 0.5 * mkt_spread, vol_edge)
        mult = (1.0, 1.6, 3.0)[regime]
        half_w *= mult

        # ---------- delta management ----------
        delta = pos / float(self.max_pos)
        hedge_band = (0.45, 0.30, 0.10)[regime] * self.max_pos
        # Lean quotes against inventory (like adjusting theo to lay off deltas)
        skew = -delta * half_w * 1.2
        center = fair + skew

        # Hard hedge outside the band: hit the stock, don't wait.
        hedge_qty = 0
        if abs(pos) > hedge_band:
            excess = abs(pos) - hedge_band
            hedge_qty = int(min(self.max_qty, math.ceil(excess)))
            if hedge_qty > 0:
                side = "sell" if pos > 0 else "buy"
                orders.append({"side": side, "type": "market", "qty": hedge_qty})
                pos_after = pos - hedge_qty if pos > 0 else pos + hedge_qty
            else:
                pos_after = pos
        else:
            pos_after = pos

        # ---------- quoting: two-sided market, two levels ----------
        base_size = (self.max_qty, max(3, self.max_qty // 2), max(1, self.max_qty // 4))[regime]
        buy_cap = max(0, self.max_pos - pos_after)
        sell_cap = max(0, self.max_pos + pos_after)
        if hedge_qty > 0:
            # don't quote on the same side we're actively hedging into the opposite of
            if pos > 0:
                buy_cap = 0
            else:
                sell_cap = 0

        inv_frac = pos_after / float(self.max_pos)
        bid_size = int(round(base_size * max(0.2, 1.0 - max(0.0, inv_frac) * 1.5)))
        ask_size = int(round(base_size * max(0.2, 1.0 + min(0.0, inv_frac) * 1.5)))

        bid1 = self._round_down(center - half_w)
        ask1 = self._round_up(center + half_w)
        # Stay passive: never cross the market with quotes
        if have_ask:
            bid1 = min(bid1, self._round_down(best_ask - tick))
        if have_bid:
            ask1 = max(ask1, self._round_up(best_bid + tick))
        if ask1 <= bid1:
            ask1 = bid1 + tick

        step2 = max(tick, self._round_up(0.75 * half_w))
        levels = [(bid1, ask1, 1.0), (bid1 - step2, ask1 + step2, 0.8)]
        if regime == 2:
            levels = levels[:1]  # in a crash, show one small market only

        for b_px, a_px, frac in levels:
            if len(orders) >= self.max_orders:
                break
            q = min(self.max_qty, int(round(bid_size * frac)), buy_cap)
            if q > 0 and b_px > 0:
                orders.append({"side": "buy", "type": "limit", "price": round(b_px, 2), "qty": q})
                buy_cap -= q
            if len(orders) >= self.max_orders:
                break
            q = min(self.max_qty, int(round(ask_size * frac)), sell_cap)
            if q > 0 and a_px > 0:
                orders.append({"side": "sell", "type": "limit", "price": round(a_px, 2), "qty": q})
                sell_cap -= q

        return orders[: self.max_orders]
