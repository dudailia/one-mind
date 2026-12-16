# Strategy: Spread-regime market maker that quotes inside wide spreads, scales size with spread z-score, leans quotes and takes liquidity based on which side of the book drove recent spread changes, and forces small trades when the spread is cheap to cross so it never sits idle.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.spread_hist = []
        self.hist_len = 150
        self.prev_bid = None
        self.prev_ask = None
        self.prev_spread = None
        self.sig = 0.0
        self.last_pos = 0
        self.idle = 0
        self.flip = 1
        self.wide_flag = 0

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

        # activity bookkeeping
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if (bb is None or not np.isfinite(bb) or bb <= 0) and bids:
            bb = bids[0][0]
        if (ba is None or not np.isfinite(ba) or ba <= 0) and asks:
            ba = asks[0][0]
        if bb is None or ba is None or not np.isfinite(bb) or not np.isfinite(ba) or ba <= bb or bb <= 0:
            return []
        bb = float(bb)
        ba = float(ba)

        s = max(1, int(round((ba - bb) / tick)))  # spread in ticks

        # spread statistics
        self.spread_hist.append(s)
        if len(self.spread_hist) > self.hist_len:
            self.spread_hist.pop(0)
        arr = np.asarray(self.spread_hist, dtype=float)
        mean_s = float(arr.mean())
        std_s = float(arr.std()) if len(arr) > 5 else 1.0
        if std_s < 0.5:
            std_s = 0.5
        z = (s - mean_s) / std_s
        med_s = float(np.median(arr))

        # spread change decomposition: which side drove the change
        sig_raw = 0.0
        dspread = 0
        if self.prev_bid is not None:
            dspread = s - self.prev_spread
            if dspread != 0:
                ask_contrib = (ba - self.prev_ask) / tick   # >0: ask retreated (widening on ask side)
                bid_contrib = (self.prev_bid - bb) / tick   # >0: bid retreated (widening on bid side)
                # ask-side withdrawal / bid-side improvement -> bullish; opposite -> bearish
                sig_raw = float(np.clip(ask_contrib - bid_contrib, -3.0, 3.0))
        self.sig = 0.75 * self.sig + 0.25 * sig_raw
        sig = float(np.clip(self.sig, -2.0, 2.0))

        # compression event: spread was wide, now snaps back to tight
        compression = (self.prev_spread is not None and
                       self.prev_spread >= max(2, mean_s + std_s) and s <= max(1, med_s))

        self.prev_bid, self.prev_ask, self.prev_spread = bb, ba, s

        # price band (approximate exchange reference)
        tp = obs.get("trade_prices") or []
        ref = float(np.mean(tp)) if len(tp) > 0 else 0.5 * (bb + ba)
        lo, hi = ref * 0.955, ref * 1.045

        inv = pos / float(self.max_pos)
        buy_cap = self.max_pos - pos
        sell_cap = self.max_pos + pos

        orders = []
        mkt_buy = 0
        mkt_sell = 0

        # ---- spread-driven liquidity taking ----
        cheap = s <= max(1, int(math.floor(med_s)))
        if compression and abs(sig) > 0.3:
            q = min(4, self.max_qty)
            if sig > 0:
                mkt_buy = q
            else:
                mkt_sell = q
        elif cheap and abs(sig) > 1.0:
            q = min(3, self.max_qty)
            if sig > 0:
                mkt_buy = q
            else:
                mkt_sell = q

        # risk control: reduce extreme inventory when spread is cheap
        if abs(inv) >= 0.85 and (cheap or abs(inv) >= 0.95):
            if pos > 0:
                mkt_sell = max(mkt_sell, 5)
                mkt_buy = 0
            else:
                mkt_buy = max(mkt_buy, 5)
                mkt_sell = 0

        # activity enforcement
        if mkt_buy == 0 and mkt_sell == 0 and self.idle >= 2:
            q = 2 if s <= 2 else 1
            if abs(inv) > 0.4:
                d = -1 if pos > 0 else 1
            elif abs(sig) > 0.1:
                d = 1 if sig > 0 else -1
            elif pos != 0:
                d = -1 if pos > 0 else 1
            else:
                d = self.flip
                self.flip = -self.flip
            if d > 0:
                mkt_buy = q
            else:
                mkt_sell = q

        mkt_buy = min(mkt_buy, buy_cap, self.max_qty)
        mkt_sell = min(mkt_sell, sell_cap, self.max_qty)
        if mkt_buy > 0:
            orders.append({"side": "buy", "type": "market", "qty": int(mkt_buy)})
            buy_cap -= mkt_buy
        if mkt_sell > 0:
            orders.append({"side": "sell", "type": "market", "qty": int(mkt_sell)})
            sell_cap -= mkt_sell

        # ---- passive quoting driven by spread regime ----
        if s >= 3 or (s >= 2 and z > 0.3):
            bid_px = bb + tick
            ask_px = ba - tick
        else:
            bid_px = bb
            ask_px = ba

        # lean quotes with spread-change signal
        if sig > 0.6 and s >= 2:
            bid_px = min(bid_px + tick, ba - tick)
        elif sig < -0.6 and s >= 2:
            ask_px = max(ask_px - tick, bb + tick)

        # inventory skew
        if inv > 0.3:
            ask_px = max(ask_px - tick, bb + tick)
            bid_px = bid_px - tick
        elif inv < -0.3:
            bid_px = min(bid_px + tick, ba - tick)
            ask_px = ask_px + tick

        if bid_px >= ask_px:
            mid = 0.5 * (bb + ba)
            bid_px = math.floor(mid / tick - 0.5) * tick
            ask_px = bid_px + tick

        # size scales with spread width (more edge when wide)
        base = 3.0 + 3.0 * max(0.0, min(2.0, z + 0.5)) + (1.0 if s >= 2 else 0.0)
        base = min(base, float(self.max_qty))
        buy_q = base * (1.0 - inv) * (1.0 + 0.25 * sig)
        sell_q = base * (1.0 + inv) * (1.0 - 0.25 * sig)
        if inv > 0.7:
            buy_q = 0
        if inv < -0.7:
            sell_q = 0

        buy_q = int(max(0, min(self.max_qty, buy_cap, round(buy_q))))
        sell_q = int(max(0, min(self.max_qty, sell_cap, round(sell_q))))

        bid_px = self._rp(min(max(bid_px, lo), hi))
        ask_px = self._rp(min(max(ask_px, lo), hi))
        if ask_px <= bid_px:
            ask_px = self._rp(bid_px + tick)

        if buy_q > 0 and len(orders) < self.max_orders:
            orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": buy_q})
        if sell_q > 0 and len(orders) < self.max_orders:
            orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": sell_q})

        # second layer one tick deeper when spread is wide
        if s >= 3 and len(orders) + 2 <= self.max_orders:
            q2b = int(min(self.max_qty, max(0, buy_cap - buy_q), max(0, round(buy_q / 2))))
            q2s = int(min(self.max_qty, max(0, sell_cap - sell_q), max(0, round(sell_q / 2))))
            if q2b > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._rp(min(max(bid_px - tick, lo), hi)), "qty": q2b})
            if q2s > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._rp(min(max(ask_px + tick, lo), hi)), "qty": q2s})

        return orders[: self.max_orders]
