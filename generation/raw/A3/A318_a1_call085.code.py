import math
import numpy as np


class Strategy:
    """
    Absorption-Elasticity Market Maker.

    Fair value is the mid price plus two adjustments:
      1. A depth-decayed microprice tilt. Book levels are weighted geometrically by
         distance from the touch, so thin far levels count for less.
      2. An absorption/elasticity residual. We learn online how much price normally
         moves per unit of signed aggressive flow (a running "lambda"). Over a recent
         trade window, we compare the realised price change with lambda * flow.
         - Heavy flow with little price move means a hidden counterparty is absorbing
           it, so we lean against the flow.
         - A price move with little flow means the book is thin or repricing, so we
           lean with the move.
    We quote around the fair value. The half-width scales with an EWMA of tick-level
    volatility and with a toxicity measure (how one-sided and how impactful recent flow
    is). Quotes are skewed by inventory, and we take liquidity only when the fair value
    clears the touch by a volatility-scaled margin.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_mid = None
        self.vol = 2.0 * self.tick          # EWMA of |delta mid|
        self.lam = None                     # running price impact per share of flow
        self.lam_alpha = 0.03
        self.vol_alpha = 0.05
        self.sig_ewma = 0.0                 # smoothed absorption signal
        self.tox = 0.0                      # smoothed toxicity, 0..1
        self.last_trade_sig = None

    # ---------- helpers ----------
    def _floor_tick(self, x):
        return round(math.floor(x / self.tick + 1e-9) * self.tick, 10)

    def _ceil_tick(self, x):
        return round(math.ceil(x / self.tick - 1e-9) * self.tick, 10)

    def _depth_micro(self, bids, asks, mid, best_bid, best_ask):
        decay = 0.55
        wb = 0.0
        wa = 0.0
        w = 1.0
        for i in range(min(5, len(bids))):
            try:
                wb += w * float(bids[i][1])
            except Exception:
                pass
            w *= decay
        w = 1.0
        for i in range(min(5, len(asks))):
            try:
                wa += w * float(asks[i][1])
            except Exception:
                pass
            w *= decay
        tot = wb + wa
        if tot <= 0:
            return 0.0, 0.0
        imb = (wb - wa) / tot  # in [-1, 1]
        half_spread = max(0.5 * (best_ask - best_bid), 0.5 * self.tick)
        # Microprice-style tilt, gently compressed.
        return imb * half_spread * 0.9, imb

    def _absorption(self, prices, vols):
        n = min(len(prices), len(vols))
        if n < 6:
            return 0.0, 0.0
        win = min(20, n)
        p = prices[-win:]
        v = vols[-win:]
        flow = float(sum(v))
        gross = float(sum(abs(x) for x in v)) + 1e-9
        dp = float(p[-1]) - float(p[0])

        # Update lambda only when the trade tape has changed.
        sig = (float(prices[-1]), float(vols[-1]), n)
        if sig != self.last_trade_sig:
            self.last_trade_sig = sig
            if abs(flow) > 1e-9:
                inst = abs(dp) / (abs(flow) + 1.0)
                if self.lam is None:
                    self.lam = max(inst, 1e-6)
                else:
                    self.lam += self.lam_alpha * (inst - self.lam)
        lam = self.lam if self.lam is not None else 0.0

        expected = lam * flow
        resid = dp - expected
        one_sided = abs(flow) / gross  # 0..1

        # Toxicity: one-sided flow that also moves the price in its direction.
        moved_with = 1.0 if (dp * flow) > 0 else 0.0
        tox_inst = one_sided * moved_with
        return resid, tox_inst

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._on_tick(obs)
        except Exception:
            return []

    def _on_tick(self, obs):
        tick = self.tick
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        mid = obs.get("mid")
        pos = int(obs.get("position", 0) or 0)

        def bad(x):
            return x is None or not isinstance(x, (int, float)) or math.isnan(x) or math.isinf(x)

        if bad(best_bid) and bids:
            best_bid = float(bids[0][0])
        if bad(best_ask) and asks:
            best_ask = float(asks[0][0])
        if bad(best_bid) or bad(best_ask) or best_bid <= 0 or best_ask <= 0:
            return self._flatten_only(pos)
        best_bid = float(best_bid)
        best_ask = float(best_ask)
        if best_ask <= best_bid:
            return []
        if bad(mid):
            mid = 0.5 * (best_bid + best_ask)
        mid = float(mid)
        spread = best_ask - best_bid

        # Volatility
        if self.prev_mid is not None:
            d = abs(mid - self.prev_mid)
            self.vol += self.vol_alpha * (d - self.vol)
        self.prev_mid = mid
        vol = max(self.vol, 0.5 * tick)

        # Signals
        micro_tilt, imb = self._depth_micro(bids, asks, mid, best_bid, best_ask)
        prices = list(obs.get("trade_prices") or [])
        tvols = list(obs.get("trade_volumes") or [])
        resid, tox_inst = self._absorption(prices, tvols)

        self.sig_ewma += 0.3 * (resid - self.sig_ewma)
        self.tox += 0.1 * (tox_inst - self.tox)

        abs_adj = 0.35 * self.sig_ewma
        cap = 2.5 * vol + spread
        abs_adj = max(-cap, min(cap, abs_adj))

        fair = mid + micro_tilt + abs_adj

        # Inventory skew
        inv = pos / float(self.max_pos)
        skew = inv * (1.5 * vol + 0.6 * spread + 2 * tick)
        fair_q = fair - skew

        # Half-width: volatility plus toxicity widening, never tighter than one tick.
        half = max(tick, 0.35 * spread, 1.2 * vol) * (1.0 + 1.5 * self.tox)

        orders = []
        room_buy = self.max_pos - pos
        room_sell = self.max_pos + pos

        # ----- Opportunistic taking -----
        take_margin = 1.5 * vol + tick
        if fair - best_ask > take_margin and room_buy > 0 and inv < 0.6:
            q = min(self.max_qty, room_buy, max(1, int(self.max_qty * 0.5)))
            orders.append({"side": "buy", "type": "market", "qty": int(q)})
            room_buy -= q
        elif best_bid - fair > take_margin and room_sell > 0 and inv > -0.6:
            q = min(self.max_qty, room_sell, max(1, int(self.max_qty * 0.5)))
            orders.append({"side": "sell", "type": "market", "qty": int(q)})
            room_sell -= q

        # ----- Inventory relief under hard pressure -----
        if inv > 0.85 and fair < mid and room_sell > 0:
            q = min(self.max_qty, pos - int(0.6 * self.max_pos), room_sell)
            if q > 0:
                orders.append({"side": "sell", "type": "market", "qty": int(q)})
                room_sell -= q
        elif inv < -0.85 and fair > mid and room_buy > 0:
            q = min(self.max_qty, -pos - int(0.6 * self.max_pos), room_buy)
            if q > 0:
                orders.append({"side": "buy", "type": "market", "qty": int(q)})
                room_buy -= q

        # ----- Passive quotes (two layers per side) -----
        bid_px = self._floor_tick(fair_q - half)
        ask_px = self._ceil_tick(fair_q + half)
        bid_px = min(bid_px, self._floor_tick(best_ask - tick))
        ask_px = max(ask_px, self._ceil_tick(best_bid + tick))
        if ask_px <= bid_px:
            ask_px = round(bid_px + tick, 10)

        # Size tapering: shrink the side that would grow inventory further.
        # Toxic one-sided flow reduces the side likely to be run over.
        flow_dir = 0.0
        if tvols:
            recent = tvols[-15:]
            g = sum(abs(x) for x in recent)
            if g > 0:
                flow_dir = sum(recent) / g
        bid_scale = max(0.0, 1.0 - max(0.0, inv)) * (1.0 - 0.6 * self.tox * max(0.0, -flow_dir))
        ask_scale = max(0.0, 1.0 + min(0.0, inv)) * (1.0 - 0.6 * self.tox * max(0.0, flow_dir))

        layer_gap = max(tick, self._ceil_tick(0.8 * half + vol))
        layers = [(0, 0.6), (1, 0.4)]

        for k, frac in layers:
            if len(orders) >= self.max_orders:
                break
            q = int(round(self.max_qty * frac * bid_scale * 1.6))
            q = min(q, self.max_qty, room_buy)
            px = round(bid_px - k * layer_gap, 10)
            if q > 0 and px > 0:
                orders.append({"side": "buy", "type": "limit", "price": float(px), "qty": int(q)})
                room_buy -= q
            if len(orders) >= self.max_orders:
                break
            q = int(round(self.max_qty * frac * ask_scale * 1.6))
            q = min(q, self.max_qty, room_sell)
            px = round(ask_px + k * layer_gap, 10)
            if q > 0 and px > 0:
                orders.append({"side": "sell", "type": "limit", "price": float(px), "qty": int(q)})
                room_sell -= q

        return orders[: self.max_orders]

    def _flatten_only(self, pos):
        if pos > 0:
            return [{"side": "sell", "type": "market", "qty": int(min(self.max_qty, pos))}]
        if pos < 0:
            return [{"side": "buy", "type": "market", "qty": int(min(self.max_qty, -pos))}]
        return []
