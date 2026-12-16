import math
import numpy as np


class Strategy:
    """
    Sub-second perp-style market maker, translated to FLSH.
    No view. Quote both sides around a fair value built from the book,
    lean the quotes to shed inventory, widen when flow turns one-sided,
    and pull the side that adds risk when the tape gets violent.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.last_mid = None
        self.var = (2.0 * self.tick) ** 2      # EWMA variance of mid changes
        self.var_slow = (2.0 * self.tick) ** 2
        self.lam = 0.94
        self.lam_slow = 0.995
        self.cooldown = 0                       # steps left with quotes pulled
        self.last_trade_sig = None

    # ---------------- helpers ----------------
    def _rb(self, p):
        # round down to tick (bids)
        return round(math.floor(p / self.tick + 1e-9) * self.tick, 2)

    def _ra(self, p):
        # round up to tick (asks)
        return round(math.ceil(p / self.tick - 1e-9) * self.tick, 2)

    @staticmethod
    def _ok(x):
        return x is not None and isinstance(x, (int, float)) and math.isfinite(x) and x > 0

    # ---------------- main ----------------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        tick = self.tick
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        pos = int(obs.get("position", 0) or 0)
        tp = list(obs.get("trade_prices") or [])
        tv = list(obs.get("trade_volumes") or [])

        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if not self._ok(bb) and bids:
            bb = float(bids[0][0])
        if not self._ok(ba) and asks:
            ba = float(asks[0][0])
        mid = obs.get("mid")
        if not self._ok(mid):
            if self._ok(bb) and self._ok(ba):
                mid = 0.5 * (bb + ba)
            elif tp:
                mid = float(tp[-1])
            elif self.last_mid is not None:
                mid = self.last_mid
            else:
                return []
        mid = float(mid)
        if not self._ok(bb):
            bb = mid - tick
        if not self._ok(ba):
            ba = mid + tick
        bb, ba = float(bb), float(ba)
        if ba <= bb:
            bb, ba = mid - tick, mid + tick
        spread = ba - bb

        # ---------- volatility / shock detection ----------
        vol_prev = math.sqrt(self.var)
        shock = False
        if self.last_mid is not None:
            dm = mid - self.last_mid
            if abs(dm) > 4.0 * vol_prev and abs(dm) > 3.0 * tick:
                shock = True
            self.var = self.lam * self.var + (1 - self.lam) * dm * dm
            self.var_slow = self.lam_slow * self.var_slow + (1 - self.lam_slow) * dm * dm
        self.last_mid = mid
        vol = math.sqrt(self.var)
        vol_slow = math.sqrt(self.var_slow)
        vol_ratio = vol / max(vol_slow, 1e-9)

        # ---------- trade flow (who is hitting whom) ----------
        n = min(len(tv), len(tp))
        flow_imb = 0.0
        recent_burst = 0.0
        if n > 0:
            w = np.asarray(tv[-20:], dtype=float)
            tot = float(np.sum(np.abs(w)))
            if tot > 0:
                flow_imb = float(np.sum(w)) / tot
            # violent tape: price range across last few prints vs normal vol
            pr = np.asarray(tp[-10:], dtype=float)
            if pr.size >= 2:
                recent_burst = float(pr.max() - pr.min())

        if recent_burst > 8.0 * max(vol_slow, tick) and recent_burst > 6 * tick:
            shock = True
        if vol_ratio > 3.0:
            shock = True
        if abs(flow_imb) > 0.85 and n >= 10:
            shock = True
        if shock:
            self.cooldown = 3
        violent = self.cooldown > 0
        if self.cooldown > 0:
            self.cooldown -= 1

        # ---------- book imbalance / microprice ----------
        bq = float(sum(q for _, q in bids[:3])) if bids else 0.0
        aq = float(sum(q for _, q in asks[:3])) if asks else 0.0
        if bq + aq > 0:
            book_imb = (bq - aq) / (bq + aq)
        else:
            book_imb = 0.0
        b1 = float(bids[0][1]) if bids else 1.0
        a1 = float(asks[0][1]) if asks else 1.0
        micro = (bb * a1 + ba * b1) / max(a1 + b1, 1e-9)

        fair = 0.5 * mid + 0.5 * micro
        # lean toward where informed flow is pushing -- don't stand in front of it
        fair += 0.35 * flow_imb * max(vol, tick) + 0.25 * book_imb * spread * 0.5

        # ---------- half-spread: tight when balanced, wide when toxic ----------
        base_half = max(tick, 0.25 * spread, 1.0 * vol)
        tox = 1.0 + 1.0 * abs(flow_imb) + 0.5 * max(0.0, vol_ratio - 1.0)
        half = base_half * tox
        if violent:
            half *= 2.0

        # ---------- inventory skew: inventory is the enemy ----------
        inv = pos / float(self.max_pos)
        skew_unit = max(3.0 * tick, 2.0 * vol, half)
        reservation = fair - inv * skew_unit * (1.0 + 1.5 * abs(inv))

        bid_px = reservation - half
        ask_px = reservation + half

        # stay maker: never cross; only step ahead of the touch by one tick
        # on the risk-adding side, allow the shedding side to lean to the far touch
        if pos > 0:
            ask_px = max(ask_px, bb + tick)
            bid_px = min(bid_px, bb + tick, ba - tick)
        elif pos < 0:
            bid_px = min(bid_px, ba - tick)
            ask_px = max(ask_px, ba - tick, bb + tick)
        else:
            bid_px = min(bid_px, bb + tick, ba - tick)
            ask_px = max(ask_px, ba - tick, bb + tick)

        bid_px = self._rb(bid_px)
        ask_px = self._ra(ask_px)
        if ask_px - bid_px < tick - 1e-9:
            # collapse guard
            if inv > 0:
                bid_px = self._rb(ask_px - tick)
            else:
                ask_px = self._ra(bid_px + tick)
        if bid_px <= 0:
            bid_px = None

        # ---------- sizing ----------
        room_buy = max(0, self.max_pos - pos)
        room_sell = max(0, self.max_pos + pos)
        size_scale = 1.0 / tox
        buy_size = self.max_qty * size_scale * (1.0 - max(0.0, inv)) ** 1.5
        sell_size = self.max_qty * size_scale * (1.0 - max(0.0, -inv)) ** 1.5
        # shedding side gets full size
        if pos > 0:
            sell_size = self.max_qty
        elif pos < 0:
            buy_size = self.max_qty
        if inv > 0.8:
            buy_size = 0
        if inv < -0.8:
            sell_size = 0
        if violent:
            # pull the side that adds risk; only keep the side that flattens
            if pos >= 0:
                buy_size = 0
            if pos <= 0:
                sell_size = 0

        buy_size = int(max(0, min(self.max_qty, room_buy, round(buy_size))))
        sell_size = int(max(0, min(self.max_qty, room_sell, round(sell_size))))

        orders = []

        # ---------- emergency flatten when the tape is violent and we're heavy ----------
        if violent and abs(inv) > 0.5:
            excess = abs(pos) - int(0.4 * self.max_pos)
            q = int(min(self.max_qty, max(0, excess)))
            if q > 0:
                orders.append({"side": "sell" if pos > 0 else "buy", "type": "market", "qty": q})
                if pos > 0:
                    room_sell -= q
                    sell_size = min(sell_size, max(0, room_sell))
                else:
                    room_buy -= q
                    buy_size = min(buy_size, max(0, room_buy))
        elif abs(inv) >= 0.95 and spread <= 3 * tick:
            # hard limit: pay a tight spread to get off the rail
            q = int(min(self.max_qty, abs(pos) - int(0.85 * self.max_pos)))
            if q > 0:
                orders.append({"side": "sell" if pos > 0 else "buy", "type": "market", "qty": q})

        # ---------- inner quotes ----------
        if buy_size > 0 and bid_px is not None:
            orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": buy_size})
        if sell_size > 0:
            orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": sell_size})

        # ---------- outer layer: catch overshoots further out, calm tape only ----------
        if not violent:
            step_out = max(2 * tick, self._ra(half))
            room_buy2 = room_buy - buy_size
            room_sell2 = room_sell - sell_size
            ob = int(min(self.max_qty, room_buy2, round(buy_size * 0.6)))
            os_ = int(min(self.max_qty, room_sell2, round(sell_size * 0.6)))
            if ob > 0 and bid_px is not None and inv < 0.5:
                p = self._rb(bid_px - step_out)
                if p > 0:
                    orders.append({"side": "buy", "type": "limit", "price": p, "qty": ob})
            if os_ > 0 and inv > -0.5:
                orders.append({"side": "sell", "type": "limit", "price": self._ra(ask_px + step_out), "qty": os_})

        return orders[: self.max_orders]
