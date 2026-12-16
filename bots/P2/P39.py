import math
import numpy as np


class Strategy:
    """
    Short-vol premium collector, 2017 style.
    Sell the quiet: make markets on both sides while the tape is calm and
    collect the spread. Fade small moves back toward a slow fair value.
    Watch the steamroller: if realized vol spikes, the price breaks its range,
    or equity drops hard, close everything at market at once, then sit out
    until things are quiet again.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.hist_len = 400
        self.warmup = 30

        # volatility state
        self.base_var = None          # slow EWMA of squared returns (the "normal" vol)
        self.fast_var = None          # fast EWMA of squared returns
        self.base_alpha = 0.01
        self.fast_alpha = 0.2

        # fair value for range trading
        self.fair = None
        self.fair_alpha = 0.05

        # regime
        self.panic_until = -1
        self.cooldown = 40
        self.spike_mult = 2.5         # fast vol / base vol to trigger the exit
        self.calm_mult = 1.4          # must fall back under this to resume
        self.range_break_sigmas = 6.0

        # equity tracking for the steamroller stop
        self.peak_equity = None
        self.dd_frac_stop = 0.004     # drawdown as fraction of notional capacity

    # ---------- helpers ----------
    def _round_down(self, p):
        return math.floor(p / self.tick + 1e-9) * self.tick

    def _round_up(self, p):
        return math.ceil(p / self.tick - 1e-9) * self.tick

    def _flatten(self, position):
        orders = []
        remaining = abs(position)
        side = "sell" if position > 0 else "buy"
        n = 0
        while remaining > 0 and n < self.max_orders:
            q = min(self.max_qty, remaining)
            orders.append({"side": side, "type": "market", "qty": int(q)})
            remaining -= q
            n += 1
        return orders

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        step = int(obs.get("step", 0))
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        mid = obs.get("mid")

        valid_book = (
            best_bid is not None and best_ask is not None
            and isinstance(best_bid, (int, float)) and isinstance(best_ask, (int, float))
            and math.isfinite(best_bid) and math.isfinite(best_ask)
            and best_bid > 0 and best_ask > best_bid
        )
        if mid is None or not isinstance(mid, (int, float)) or not math.isfinite(mid) or mid <= 0:
            if valid_book:
                mid = 0.5 * (best_bid + best_ask)
            else:
                tp = obs.get("trade_prices") or []
                mid = float(tp[-1]) if tp else None
        if mid is None or mid <= 0:
            return self._flatten(pos) if (pos != 0 and step <= self.panic_until) else []
        mid = float(mid)

        # ---- update vol estimates ----
        if self.mids:
            prev = self.mids[-1]
            r = math.log(mid / prev) if prev > 0 else 0.0
            r2 = r * r
            if self.base_var is None:
                self.base_var = r2
                self.fast_var = r2
            else:
                self.fast_var += self.fast_alpha * (r2 - self.fast_var)
                # base vol learns slowly and only from calm-ish data so a spike
                # doesn't instantly redefine "normal"
                capped = min(r2, 9.0 * self.base_var) if self.base_var > 0 else r2
                self.base_var += self.base_alpha * (capped - self.base_var)
        self.mids.append(mid)
        if len(self.mids) > self.hist_len:
            self.mids = self.mids[-self.hist_len:]

        if self.fair is None:
            self.fair = mid
        else:
            self.fair += self.fair_alpha * (mid - self.fair)

        equity = cash + pos * mid
        if self.peak_equity is None:
            self.peak_equity = equity
        self.peak_equity = max(self.peak_equity, equity)

        if step < self.warmup or len(self.mids) < self.warmup or self.base_var is None:
            return []

        base_sig = math.sqrt(max(self.base_var, 1e-12))
        fast_sig = math.sqrt(max(self.fast_var, 0.0))
        price_sig = max(base_sig * mid, self.tick * 0.5)

        # ---- steamroller detection ----
        spike = fast_sig > self.spike_mult * base_sig and fast_sig * mid > self.tick

        n = min(20, len(self.mids) - 1)
        move = abs(mid - self.mids[-1 - n])
        range_break = move > self.range_break_sigmas * price_sig * math.sqrt(n) and move > 3 * self.tick

        # tape check: one-sided aggressive flow
        vols = obs.get("trade_volumes") or []
        flow_break = False
        if len(vols) >= 20:
            recent = np.asarray(vols[-20:], dtype=float)
            tot = float(np.sum(np.abs(recent)))
            if tot > 0 and abs(float(np.sum(recent))) / tot > 0.8:
                flow_break = True

        dd_limit = self.dd_frac_stop * self.max_pos * mid
        drawdown = self.peak_equity - equity
        dd_break = drawdown > max(dd_limit, 20 * self.tick * self.max_pos * 0.1)

        if spike or range_break or dd_break or (flow_break and abs(pos) > self.max_pos // 2):
            self.panic_until = step + self.cooldown
            if dd_break:
                self.peak_equity = equity
            return self._flatten(pos)

        if step <= self.panic_until:
            # still in the penalty box: stay flat
            return self._flatten(pos) if pos != 0 else []

        # require vol to actually calm down before selling premium again
        if fast_sig > self.calm_mult * base_sig and fast_sig * mid > self.tick:
            return self._flatten(pos) if pos != 0 else []

        if not valid_book:
            return []

        # ---- calm regime: sell the range, collect the spread ----
        best_bid = float(best_bid)
        best_ask = float(best_ask)
        spread = best_ask - best_bid

        inv = pos / float(self.max_pos)
        # fade deviations from fair (range bet) and lean against inventory
        dev = (mid - self.fair)
        center = mid - 0.5 * dev - inv * max(spread, 2 * self.tick) * 1.5

        half = max(spread / 2.0, self.tick, 0.75 * price_sig)
        bid_px = self._round_down(center - half)
        ask_px = self._round_up(center + half)

        # improve inside the spread if wide, never cross
        if spread >= 3 * self.tick:
            bid_px = max(bid_px, self._round_down(best_bid + self.tick)) if inv < 0.5 else bid_px
            ask_px = min(ask_px, self._round_up(best_ask - self.tick)) if inv > -0.5 else ask_px
        bid_px = min(bid_px, best_ask - self.tick)
        ask_px = max(ask_px, best_bid + self.tick)
        if bid_px >= ask_px:
            bid_px = self._round_down(best_bid)
            ask_px = self._round_up(best_ask)
        bid_px = round(bid_px, 2)
        ask_px = round(ask_px, 2)

        # sizing: steady small coins, scaled down as inventory builds
        calm_factor = max(0.3, min(1.0, 1.5 - fast_sig / max(base_sig, 1e-12) * 0.5))
        base_q = max(1, int(round(self.max_qty * calm_factor)))
        buy_room = self.max_pos - pos
        sell_room = self.max_pos + pos
        buy_q = int(min(base_q * max(0.0, 1.0 - max(inv, 0.0) * 1.5), buy_room, self.max_qty))
        sell_q = int(min(base_q * max(0.0, 1.0 + min(inv, 0.0) * 1.5), sell_room, self.max_qty))

        orders = []
        if buy_q > 0 and bid_px > 0:
            orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": buy_q})
        if sell_q > 0 and ask_px > 0:
            orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": sell_q})

        # second layer deeper in the book: extra premium if the range gets tested
        if len(orders) < self.max_orders:
            deep = max(2 * self.tick, round(1.5 * half / self.tick) * self.tick)
            q2 = max(1, base_q // 2)
            if buy_q > 0 and buy_room - buy_q > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": round(self._round_down(bid_px - deep), 2),
                               "qty": int(min(q2, buy_room - buy_q))})
            if sell_q > 0 and sell_room - sell_q > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": round(self._round_up(ask_px + deep), 2),
                               "qty": int(min(q2, sell_room - sell_q))})

        return [o for o in orders if o["qty"] > 0 and (o["type"] == "market" or o["price"] > 0)][: self.max_orders]
