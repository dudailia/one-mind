import math
import numpy as np


class Strategy:
    """
    Two-sided market maker, run like a 2022 offshore perp desk:
      - fair value = microprice, leaned on recent aggressor flow
      - spread scales with realized short-horizon volatility
      - reservation price skews hard against inventory
      - when tape goes one-sided (cascade), pull or widen the side getting run over
      - sticky-inventory panic valve: cross the spread to dump when near the limit
      - layered quotes so we keep queue presence a few ticks back
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.last_mid = None
        self.var = None            # EWMA variance of mid changes
        self.vol_alpha = 0.06
        self.flow_ema = 0.0        # EWMA of normalized tape imbalance
        self.flow_alpha = 0.25
        self.mid_hist = []
        self.max_hist = 60

        # knobs
        self.base_half_ticks = 1.0
        self.vol_mult = 1.2
        self.inv_skew_ticks = 6.0      # skew in ticks at full inventory (scaled by vol)
        self.flow_lean = 0.6           # fraction of vol to lean fair on flow
        self.toxic_thresh = 0.55       # flow imbalance above which a side is considered toxic
        self.dump_frac = 0.85          # inventory fraction that triggers a market dump
        self.levels = 3

    # ---------- helpers ----------
    def _round_down(self, p):
        return math.floor(p / self.tick + 1e-9) * self.tick

    def _round_up(self, p):
        return math.ceil(p / self.tick - 1e-9) * self.tick

    @staticmethod
    def _ok(x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0) or 0)
        mid = obs.get("mid")
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        have_bid = self._ok(best_bid)
        have_ask = self._ok(best_ask)
        if not self._ok(mid):
            if have_bid and have_ask:
                mid = 0.5 * (best_bid + best_ask)
            elif have_bid:
                mid = best_bid
            elif have_ask:
                mid = best_ask
            else:
                tp = obs.get("trade_prices") or []
                if not tp:
                    return []
                mid = float(tp[-1])
        mid = float(mid)

        # ----- volatility -----
        if self.last_mid is not None:
            d = mid - self.last_mid
            if self.var is None:
                self.var = max(d * d, (tick ** 2))
            else:
                self.var = (1 - self.vol_alpha) * self.var + self.vol_alpha * d * d
        self.last_mid = mid
        self.mid_hist.append(mid)
        if len(self.mid_hist) > self.max_hist:
            self.mid_hist.pop(0)
        vol = math.sqrt(self.var) if self.var is not None else tick
        vol = max(vol, 0.5 * tick)

        # ----- microprice -----
        micro = mid
        if have_bid and have_ask and bids and asks:
            bq = float(bids[0][1])
            aq = float(asks[0][1])
            if bq + aq > 0:
                micro = (best_bid * aq + best_ask * bq) / (bq + aq)
        # deeper book imbalance
        dbq = sum(float(q) for _, q in bids[:5])
        daq = sum(float(q) for _, q in asks[:5])
        book_imb = (dbq - daq) / (dbq + daq) if (dbq + daq) > 0 else 0.0

        # ----- tape flow -----
        tv = obs.get("trade_volumes") or []
        recent = tv[-15:]
        if recent:
            sv = float(sum(recent))
            av = float(sum(abs(v) for v in recent))
            imb = sv / av if av > 0 else 0.0
        else:
            imb = 0.0
        self.flow_ema = (1 - self.flow_alpha) * self.flow_ema + self.flow_alpha * imb
        flow = self.flow_ema

        # short-horizon momentum (cascade detector)
        mom = 0.0
        if len(self.mid_hist) >= 6:
            mom = (self.mid_hist[-1] - self.mid_hist[-6]) / (vol * math.sqrt(5) + 1e-12)

        # ----- fair value -----
        fair = micro + self.flow_lean * vol * flow + 0.3 * vol * book_imb

        # ----- inventory skew -----
        inv = pos / float(self.max_pos)
        skew = self.inv_skew_ticks * tick * inv * max(1.0, vol / tick) ** 0.5
        # nonlinear: get much more aggressive past half inventory
        skew *= (1.0 + 2.0 * max(0.0, abs(inv) - 0.5))
        reservation = fair - skew

        # ----- spread -----
        half = max(self.base_half_ticks * tick, self.vol_mult * vol)
        stress = min(3.0, abs(mom) / 2.0 + abs(flow))
        half *= (1.0 + 0.5 * stress)
        mkt_spread = (best_ask - best_bid) if (have_bid and have_ask) else 2 * half
        # don't be dramatically tighter than a wide market — take some of the edge
        if mkt_spread > 4 * half:
            half = max(half, 0.3 * mkt_spread)

        bid_px = self._round_down(reservation - half)
        ask_px = self._round_up(reservation + half)

        # stay passive (maker only)
        if have_ask:
            bid_px = min(bid_px, self._round_down(best_ask - tick))
        if have_bid:
            ask_px = max(ask_px, self._round_up(best_bid + tick))
        if ask_px <= bid_px:
            ask_px = bid_px + tick

        orders = []

        # ----- panic valve: dump inventory near the limit -----
        dump_level = int(self.dump_frac * self.max_pos)
        if pos >= dump_level:
            q = min(self.max_qty, pos - int(0.6 * self.max_pos))
            if q > 0:
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
        elif pos <= -dump_level:
            q = min(self.max_qty, -pos - int(0.6 * self.max_pos))
            if q > 0:
                orders.append({"side": "buy", "type": "market", "qty": int(q)})

        # ----- toxicity: pull side getting run over -----
        # strong buying flow + upward momentum -> asks are toxic; vice versa.
        quote_bid = True
        quote_ask = True
        if flow > self.toxic_thresh and mom > 1.5 and pos <= 0:
            quote_ask = False if pos > -0.3 * self.max_pos else True
        if flow < -self.toxic_thresh and mom < -1.5 and pos >= 0:
            quote_bid = False if pos < 0.3 * self.max_pos else True
        # widen the toxic side even if not pulled
        if flow > self.toxic_thresh:
            ask_px = self._round_up(ask_px + vol)
        if flow < -self.toxic_thresh:
            bid_px = self._round_down(bid_px - vol)

        # ----- sizes -----
        room_buy = self.max_pos - pos
        room_sell = self.max_pos + pos
        base = self.max_qty
        bid_size = base * max(0.0, 1.0 - max(0.0, inv)) ** 1.5
        ask_size = base * max(0.0, 1.0 + min(0.0, inv)) ** 1.5
        # reducing side gets full size
        if inv < 0:
            bid_size = base
        if inv > 0:
            ask_size = base

        slots = self.max_orders - len(orders)
        per_side = max(1, min(self.levels, slots // 2))
        step_ticks = max(1, int(round(0.7 * vol / tick)))

        # ----- layered quotes -----
        if quote_bid and room_buy > 0:
            remaining = room_buy
            for i in range(per_side):
                q = int(round(bid_size * (1.0 if i == 0 else 0.7)))
                q = min(q, self.max_qty, remaining)
                if q <= 0:
                    break
                px = round(bid_px - i * step_ticks * tick, 2)
                if px <= 0:
                    break
                orders.append({"side": "buy", "type": "limit", "price": px, "qty": int(q)})
                remaining -= q

        if quote_ask and room_sell > 0:
            remaining = room_sell
            for i in range(per_side):
                q = int(round(ask_size * (1.0 if i == 0 else 0.7)))
                q = min(q, self.max_qty, remaining)
                if q <= 0:
                    break
                px = round(ask_px + i * step_ticks * tick, 2)
                orders.append({"side": "sell", "type": "limit", "price": px, "qty": int(q)})
                remaining -= q

        return orders[: self.max_orders]
