import math
import numpy as np


class Strategy:
    """
    Sub-second perp-style market maker translated to FLSH.
    No view. Quote both sides around a fair value, lean the quotes to shed
    inventory, widen when flow turns one-sided, and pull the risk-adding side
    when the tape gets violent. Flat with the spread in my pocket.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01)) or 0.01
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.last_mid = None
        self.vol_fast = None      # EMA of |dmid|, short memory
        self.vol_slow = None      # EMA of |dmid|, baseline
        self.spread_ema = None
        self.cooldown = 0         # steps left with risk-adding quotes pulled
        self.last_pos = 0
        self.adverse = 0.0        # running estimate of how badly fills go against us

    # ---------- helpers ----------
    def _rd(self, p):
        return round(round(p / self.tick) * self.tick, 6)

    def _floor(self, p):
        return round(math.floor(p / self.tick + 1e-9) * self.tick, 6)

    def _ceil(self, p):
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, 6)

    @staticmethod
    def _ok(x):
        try:
            return x is not None and math.isfinite(float(x)) and float(x) > 0
        except Exception:
            return False

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        pos = int(obs.get("position", 0) or 0)
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")
        if not self._ok(bb) and bids:
            bb = bids[0][0]
        if not self._ok(ba) and asks:
            ba = asks[0][0]
        if not self._ok(mid):
            if self._ok(bb) and self._ok(ba):
                mid = 0.5 * (float(bb) + float(ba))
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        mid = float(mid)
        bb = float(bb) if self._ok(bb) else mid - tick
        ba = float(ba) if self._ok(ba) else mid + tick
        if ba <= bb:
            bb, ba = mid - tick, mid + tick
        mkt_spread = max(ba - bb, tick)

        # ---- volatility state ----
        dmid = 0.0 if self.last_mid is None else abs(mid - self.last_mid)
        if self.vol_fast is None:
            self.vol_fast = max(dmid, tick)
            self.vol_slow = max(dmid, tick)
            self.spread_ema = mkt_spread
        else:
            self.vol_fast = 0.7 * self.vol_fast + 0.3 * dmid
            self.vol_slow = 0.98 * self.vol_slow + 0.02 * dmid
            self.spread_ema = 0.95 * self.spread_ema + 0.05 * mkt_spread
        base_vol = max(self.vol_slow, 0.5 * tick)

        # ---- adverse selection tracking: did inventory we picked up go against us? ----
        if self.last_mid is not None and self.last_pos != 0:
            pnl_move = self.last_pos * (mid - self.last_mid) / max(abs(self.last_pos), 1)
            self.adverse = 0.97 * self.adverse + 0.03 * (-pnl_move)
        self.last_mid = mid
        self.last_pos = pos

        # ---- tape violence detection ----
        violent = False
        if dmid > max(5.0 * base_vol, 4 * tick):
            violent = True
        if self.vol_fast > max(3.0 * base_vol, 3 * tick):
            violent = True
        if mkt_spread > 3.0 * max(self.spread_ema, tick) and mkt_spread > 4 * tick:
            violent = True

        # ---- order flow imbalance from the tape ----
        vols = obs.get("trade_volumes") or []
        recent = vols[-20:]
        flow = 0.0
        if recent:
            arr = np.asarray(recent, dtype=float)
            tot = float(np.sum(np.abs(arr)))
            if tot > 0:
                w = np.linspace(0.3, 1.0, len(arr))
                flow = float(np.sum(arr * w) / np.sum(np.abs(arr) * w))
        if abs(flow) > 0.85 and len(recent) >= 8:
            violent = True  # one-way street: someone knows something

        if violent:
            self.cooldown = 3
        elif self.cooldown > 0:
            self.cooldown -= 1
        pulled = self.cooldown > 0

        # ---- book imbalance / microprice ----
        micro = mid
        imb = 0.0
        try:
            bq = float(bids[0][1]) if bids else 0.0
            aq = float(asks[0][1]) if asks else 0.0
            if bq + aq > 0:
                micro = (bb * aq + ba * bq) / (bq + aq)
            sb = sum(float(q) for _, q in bids[:5])
            sa = sum(float(q) for _, q in asks[:5])
            if sb + sa > 0:
                imb = (sb - sa) / (sb + sa)
        except Exception:
            micro, imb = mid, 0.0

        # ---- fair value: no view, just where the next print probably is ----
        fair = mid + 0.6 * (micro - mid) + 0.25 * imb * mkt_spread * 0.5 + 0.5 * flow * base_vol

        # ---- inventory skew: inventory is the enemy ----
        q = pos / float(max(self.max_pos, 1))
        skew_unit = max(2.0 * tick, 1.5 * base_vol, 0.5 * mkt_spread)
        reservation = fair - q * 3.0 * skew_unit - (q ** 3) * 4.0 * skew_unit

        # ---- half spread: tight when balanced, wider when toxic ----
        tox = abs(flow) * 0.5 + abs(imb) * 0.25 + max(self.adverse, 0.0) / max(base_vol, tick) * 0.1
        half = 0.5 * tick + 0.8 * base_vol + tox * max(base_vol, tick)
        half = max(half, 0.5 * tick)
        if self.vol_fast > 1.5 * base_vol:
            half += 0.5 * (self.vol_fast - base_vol)

        bid_px = self._floor(reservation - half)
        ask_px = self._ceil(reservation + half)

        # never cross; don't sit absurdly far back either
        bid_px = min(bid_px, self._rd(ba - tick))
        ask_px = max(ask_px, self._rd(bb + tick))
        if ask_px - bid_px < tick:
            ask_px = self._rd(bid_px + tick)

        orders = []

        # ---- emergency inventory dump ----
        hard = 0.85 * self.max_pos
        if abs(pos) >= hard:
            qty = int(min(self.max_qty, abs(pos) - int(0.6 * self.max_pos)))
            if qty > 0:
                orders.append({"side": "sell" if pos > 0 else "buy", "type": "market", "qty": qty})
                pos_after = pos - qty if pos > 0 else pos + qty
            else:
                pos_after = pos
        else:
            pos_after = pos

        # ---- sizes ----
        room_buy = max(0, self.max_pos - pos_after)
        room_sell = max(0, self.max_pos + pos_after)
        qa = pos_after / float(max(self.max_pos, 1))
        buy_sz = int(round(self.max_qty * max(0.0, 1.0 - max(qa, 0.0) * 1.5)))
        sell_sz = int(round(self.max_qty * max(0.0, 1.0 + min(qa, 0.0) * 1.5)))
        # reducing side gets full size
        if pos_after > 0:
            sell_sz = self.max_qty
        elif pos_after < 0:
            buy_sz = self.max_qty
        if abs(flow) > 0.5 or abs(imb) > 0.5:
            if flow + imb > 0:
                sell_sz = int(sell_sz * 0.5) if pos_after <= 0 else sell_sz
            else:
                buy_sz = int(buy_sz * 0.5) if pos_after >= 0 else buy_sz

        # ---- pull risk-adding quotes on a violent tape ----
        if pulled:
            if pos_after > 0:
                buy_sz = 0
                # lean in to shed: join or improve the ask
                ask_px = max(self._rd(bb + tick), min(ask_px, self._rd(ba)))
            elif pos_after < 0:
                sell_sz = 0
                bid_px = min(self._rd(ba - tick), max(bid_px, self._rd(bb)))
            else:
                return orders

        # ---- build ladder: primary quote + one backstop level ----
        def ladder(side, px, size, room):
            out = []
            if size <= 0 or room <= 0 or px <= 0:
                return out
            s1 = int(min(size, room, self.max_qty))
            if s1 > 0:
                out.append({"side": side, "type": "limit", "price": self._rd(px), "qty": s1})
                room -= s1
            if not pulled and room > 0:
                step = max(2, int(round(max(base_vol, tick) / tick))) * tick
                px2 = px - step if side == "buy" else px + step
                s2 = int(min(max(size // 2, 1), room, self.max_qty))
                if px2 > 0 and s2 > 0:
                    out.append({"side": side, "type": "limit", "price": self._rd(px2), "qty": s2})
            return out

        orders += ladder("buy", bid_px, buy_sz, room_buy)
        orders += ladder("sell", ask_px, sell_sz, room_sell)

        return orders[: self.max_orders]
