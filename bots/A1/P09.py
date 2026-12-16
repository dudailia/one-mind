import math
import numpy as np


class Strategy:
    """
    Co-located HFT market maker, 2012 style.

    Mindset: there is no long-term view, only the next few microseconds.
    - Fair value is the microprice, nudged by queue imbalance and the last few prints.
    - Earn the spread by sitting at the touch, and step in front when the spread is wide.
    - Never be the stale quote. When the book leans against a side, pull that side.
    - When the touch is clearly stale against the signal, lift or hit it in small size.
    - Inventory is risk, not a position. Skew quotes hard toward flat and dump near the limits.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Short-memory state
        self.last_mid = None
        self.mid_var = (2.0 * self.tick) ** 2   # EWMA of squared mid changes
        self.var_alpha = 0.1
        self.last_pos = 0
        self.adverse_score = 0.0                # how much fills have run against us lately
        self.last_fill_side = 0
        self.last_fill_mid = None
        self.cooldown = 0                       # steps to sit out after being picked off

        # Signal weights (in ticks)
        self.w_imb = 1.2       # weight of top-of-book imbalance
        self.w_depth = 0.5     # weight of deeper book imbalance
        self.w_flow = 1.0      # weight of recent signed trade flow
        self.take_edge = 0.9   # ticks of edge past the touch required to cross the spread
        self.pull_thresh = 0.55  # imbalance against a side that makes us pull it

    # ---------- helpers ----------
    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _floor_t(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, 2)

    def _ceil_t(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, 2)

    @staticmethod
    def _ok(x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x)

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0))
        best_bid = obs.get("best_bid")
        best_ask = obs.get("best_ask")
        mid = obs.get("mid")

        if not bids or not asks or not self._ok(best_bid) or not self._ok(best_ask):
            # One-sided or empty book: do not provide liquidity blind. Only work down inventory.
            return self._flatten_only(pos, bids, asks)

        best_bid = float(best_bid)
        best_ask = float(best_ask)
        if best_ask <= best_bid:
            return []
        if not self._ok(mid):
            mid = 0.5 * (best_bid + best_ask)
        spread = best_ask - best_bid
        spread_ticks = int(round(spread / tick))

        # Volatility of the mid in the short term
        if self.last_mid is not None:
            dm = mid - self.last_mid
            self.mid_var = (1 - self.var_alpha) * self.mid_var + self.var_alpha * dm * dm
        vol_ticks = math.sqrt(max(self.mid_var, 1e-12)) / tick

        # Detect fills, and whether they were toxic (mid moved against us right after)
        dpos = pos - self.last_pos
        if self.last_fill_side != 0 and self.last_fill_mid is not None:
            move = (mid - self.last_fill_mid) / tick * self.last_fill_side
            if move < 0:
                self.adverse_score = 0.7 * self.adverse_score + 0.3 * (-move)
            else:
                self.adverse_score = 0.85 * self.adverse_score
            self.last_fill_side = 0
        else:
            self.adverse_score *= 0.95
        if dpos != 0:
            self.last_fill_side = 1 if dpos > 0 else -1
            self.last_fill_mid = mid
        if self.adverse_score > 1.5:
            self.cooldown = 2
            self.adverse_score *= 0.5

        # Top of book queue imbalance and microprice
        bq = float(bids[0][1]) if len(bids[0]) > 1 else 0.0
        aq = float(asks[0][1]) if len(asks[0]) > 1 else 0.0
        if bq + aq > 0:
            imb1 = (bq - aq) / (bq + aq)
            micro = (best_bid * aq + best_ask * bq) / (bq + aq)
        else:
            imb1 = 0.0
            micro = mid

        # Deeper book imbalance, levels decayed by distance
        wb = 0.0
        wa = 0.0
        for i, lvl in enumerate(bids[:5]):
            wb += float(lvl[1]) * (0.6 ** i)
        for i, lvl in enumerate(asks[:5]):
            wa += float(lvl[1]) * (0.6 ** i)
        imb_d = (wb - wa) / (wb + wa) if (wb + wa) > 0 else 0.0

        # Recent signed trade flow: most recent prints matter most
        tv = obs.get("trade_volumes") or []
        flow = 0.0
        if tv:
            recent = tv[-12:]
            n = len(recent)
            num = 0.0
            den = 0.0
            for j, v in enumerate(recent):
                w = 0.75 ** (n - 1 - j)
                num += w * float(v)
                den += w * abs(float(v))
            flow = num / den if den > 0 else 0.0

        # Fair value
        signal_ticks = self.w_imb * imb1 + self.w_depth * imb_d + self.w_flow * flow
        inv_frac = pos / float(self.max_pos)
        inv_skew_ticks = -(1.5 + 0.5 * spread_ticks) * inv_frac * (1.0 + abs(inv_frac))
        fair = micro + (0.5 * signal_ticks + inv_skew_ticks) * tick

        orders = []
        room_buy = self.max_pos - pos
        room_sell = self.max_pos + pos

        # ---------- 1. Take stale liquidity when the signal is strong ----------
        edge_buy = (fair - best_ask) / tick
        edge_sell = (best_bid - fair) / tick
        took = 0
        need = self.take_edge + 0.15 * vol_ticks
        if edge_buy > need and room_buy > 0 and inv_frac < 0.6:
            q = min(self.max_qty, room_buy, max(1, int(aq)) if aq > 0 else self.max_qty)
            q = min(q, 2 + int(3 * (edge_buy - need)))
            if q > 0:
                orders.append({"side": "buy", "type": "limit", "price": self._rt(best_ask), "qty": int(q)})
                room_buy -= q
                took = 1
        elif edge_sell > need and room_sell > 0 and inv_frac > -0.6:
            q = min(self.max_qty, room_sell, max(1, int(bq)) if bq > 0 else self.max_qty)
            q = min(q, 2 + int(3 * (edge_sell - need)))
            if q > 0:
                orders.append({"side": "sell", "type": "limit", "price": self._rt(best_bid), "qty": int(q)})
                room_sell -= q
                took = -1

        # ---------- 2. Hard inventory dump near the limits ----------
        if abs(pos) >= int(0.85 * self.max_pos):
            q = min(self.max_qty, abs(pos) - int(0.6 * self.max_pos))
            if q > 0:
                if pos > 0 and took != 1:
                    orders.append({"side": "sell", "type": "market", "qty": int(q)})
                    room_sell -= q
                elif pos < 0 and took != -1:
                    orders.append({"side": "buy", "type": "market", "qty": int(q)})
                    room_buy -= q

        # ---------- 3. Make markets ----------
        if self.cooldown > 0:
            self.cooldown -= 1
            # After being run over, only quote the inventory-reducing side, at the touch.
            if pos > 0 and room_sell > 0:
                orders.append({"side": "sell", "type": "limit",
                               "price": self._rt(max(best_ask - (tick if spread_ticks > 1 else 0), best_bid + tick)),
                               "qty": int(min(self.max_qty, pos))})
            elif pos < 0 and room_buy > 0:
                orders.append({"side": "buy", "type": "limit",
                               "price": self._rt(min(best_bid + (tick if spread_ticks > 1 else 0), best_ask - tick)),
                               "qty": int(min(self.max_qty, -pos))})
            self._save(mid, pos)
            return orders[: self.max_orders]

        # Half-width scales with recent volatility. In a fast tape, step back.
        half = max(0.5 * tick, 0.5 * spread_ticks * tick * 0.5, 0.35 * vol_ticks * tick)

        bid_px = self._floor_t(fair - half)
        ask_px = self._ceil_t(fair + half)

        # Never cross the book with a passive quote. Improve at most one tick inside the touch.
        if spread_ticks >= 2:
            bid_px = min(bid_px, self._rt(best_bid + tick))
            ask_px = max(ask_px, self._rt(best_ask - tick))
        else:
            bid_px = min(bid_px, best_bid)
            ask_px = max(ask_px, best_ask)
        bid_px = min(bid_px, self._rt(best_ask - tick))
        ask_px = max(ask_px, self._rt(best_bid + tick))
        # Do not sit too far away. If we are not near the touch, we are not trading.
        bid_px = max(bid_px, self._rt(best_bid - 2 * tick))
        ask_px = min(ask_px, self._rt(best_ask + 2 * tick))
        if ask_px <= bid_px:
            ask_px = self._rt(bid_px + tick)

        # Pull the side about to get run over
        pressure = 0.6 * imb1 + 0.4 * flow
        quote_bid = room_buy > 0 and took != -1
        quote_ask = room_sell > 0 and took != 1
        if pressure < -self.pull_thresh and pos >= 0:
            quote_bid = False
        if pressure > self.pull_thresh and pos <= 0:
            quote_ask = False

        # Size: full on the flattening side, shrink on the accumulating side
        base = self.max_qty
        bid_qty = int(max(1, round(base * (1.0 - max(0.0, inv_frac)) ** 1.5)))
        ask_qty = int(max(1, round(base * (1.0 + min(0.0, inv_frac)) ** 1.5)))
        if pos < 0:
            bid_qty = max(bid_qty, min(self.max_qty, -pos))
        if pos > 0:
            ask_qty = max(ask_qty, min(self.max_qty, pos))
        bid_qty = min(bid_qty, room_buy, self.max_qty)
        ask_qty = min(ask_qty, room_sell, self.max_qty)

        if quote_bid and bid_qty > 0:
            orders.append({"side": "buy", "type": "limit", "price": self._rt(bid_px), "qty": int(bid_qty)})
            room_buy -= bid_qty
            # Second layer one tick back to hold queue position for the next level
            if room_buy > 0 and abs(inv_frac) < 0.5 and vol_ticks < 3:
                q2 = min(self.max_qty // 2, room_buy)
                if q2 > 0:
                    orders.append({"side": "buy", "type": "limit",
                                   "price": self._rt(bid_px - tick), "qty": int(q2)})
        if quote_ask and ask_qty > 0:
            orders.append({"side": "sell", "type": "limit", "price": self._rt(ask_px), "qty": int(ask_qty)})
            room_sell -= ask_qty
            if room_sell > 0 and abs(inv_frac) < 0.5 and vol_ticks < 3:
                q2 = min(self.max_qty // 2, room_sell)
                if q2 > 0:
                    orders.append({"side": "sell", "type": "limit",
                                   "price": self._rt(ask_px + tick), "qty": int(q2)})

        self._save(mid, pos)
        return orders[: self.max_orders]

    def _save(self, mid, pos):
        self.last_mid = mid
        self.last_pos = pos

    def _flatten_only(self, pos, bids, asks):
        orders = []
        if pos > 0 and bids:
            orders.append({"side": "sell", "type": "market", "qty": int(min(self.max_qty, pos))})
        elif pos < 0 and asks:
            orders.append({"side": "buy", "type": "market", "qty": int(min(self.max_qty, -pos))})
        self.last_pos = pos
        return orders
