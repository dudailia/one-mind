# Strategy: Inventory-averse two-sided market maker that quotes tight around a flow-adjusted fair value, skews quotes to shed inventory, pulls the inventory-adding side and flattens when the tape turns violent, and nudges the book if it has been idle.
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
        self.vol_ewma = None
        self.last_mid = None
        self.flip = 1
        self.base_size = 5
        self.soft_limit = 0.6 * self.max_pos

    def _rp(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _cap_buy(self, q, pos):
        return int(max(0, min(q, self.max_qty, self.max_pos - pos)))

    def _cap_sell(self, q, pos):
        return int(max(0, min(q, self.max_qty, self.max_pos + pos)))

    def on_tick(self, obs: dict) -> list:
        tick = self.tick
        pos = int(obs.get("position", 0))
        mid = float(obs.get("mid", 0.0) or 0.0)
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)
        bids = obs.get("bids", []) or []
        asks = obs.get("asks", []) or []
        prices = obs.get("trade_prices", []) or []
        vols = obs.get("trade_volumes", []) or []

        # idle tracking
        if pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        if mid <= 0 or best_bid <= 0 or best_ask <= 0 or best_ask <= best_bid:
            if mid > 0 and pos != 0:
                side = "sell" if pos > 0 else "buy"
                return [{"side": side, "type": "market", "qty": int(min(abs(pos), self.max_qty))}]
            return []

        spread = best_ask - best_bid

        # --- volatility: short vs long ---
        short_vol = 0.0
        if len(prices) >= 3:
            p = np.asarray(prices[-20:], dtype=float)
            r = np.diff(p) / np.maximum(p[:-1], 1e-9)
            short_vol = float(np.sqrt(np.mean(r * r))) if r.size else 0.0
        if self.last_mid is not None and self.last_mid > 0:
            mr = abs(mid / self.last_mid - 1.0)
            short_vol = max(short_vol, mr)
        self.last_mid = mid
        if self.vol_ewma is None:
            self.vol_ewma = short_vol if short_vol > 0 else 1e-4
        else:
            self.vol_ewma = 0.98 * self.vol_ewma + 0.02 * short_vol
        vol_ratio = short_vol / max(self.vol_ewma, 1e-6)

        # --- order flow imbalance (tape) ---
        flow = 0.0
        burst = 0.0
        if len(vols) > 0:
            v = np.asarray(vols[-20:], dtype=float)
            tot = float(np.sum(np.abs(v)))
            if tot > 0:
                flow = float(np.sum(v)) / tot
            recent = np.abs(np.asarray(vols[-5:], dtype=float))
            avg = float(np.mean(np.abs(np.asarray(vols, dtype=float)))) + 1e-9
            burst = float(np.mean(recent)) / avg

        # --- book imbalance ---
        bq = sum(float(q) for _, q in bids[:3]) if bids else 0.0
        aq = sum(float(q) for _, q in asks[:3]) if asks else 0.0
        book_imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0

        violent = (vol_ratio > 2.5 and short_vol > 0) or burst > 3.0 or abs(flow) > 0.85

        orders = []
        inv = pos / float(self.max_pos)

        # --- violent tape: pull the inventory-adding side, shed risk ---
        if violent:
            if abs(pos) > 0.2 * self.max_pos:
                q = int(min(abs(pos) // 2 + 1, self.max_qty))
                side = "sell" if pos > 0 else "buy"
                orders.append({"side": side, "type": "market", "qty": q})
            elif pos > 0:
                q = self._cap_sell(min(pos, self.base_size), pos)
                if q > 0:
                    orders.append({"side": "sell", "type": "limit", "price": self._rp(best_ask - (tick if spread > tick * 1.5 else 0)), "qty": q})
            elif pos < 0:
                q = self._cap_buy(min(-pos, self.base_size), pos)
                if q > 0:
                    orders.append({"side": "buy", "type": "limit", "price": self._rp(best_bid + (tick if spread > tick * 1.5 else 0)), "qty": q})
            else:
                # flat in a storm: stay wide and small
                wide = max(spread, 4 * tick)
                orders.append({"side": "buy", "type": "limit", "price": self._rp(mid - wide), "qty": 1})
                orders.append({"side": "sell", "type": "limit", "price": self._rp(mid + wide), "qty": 1})
            return orders[: self.max_orders]

        # --- fair value: mid nudged by flow, pushed away from inventory ---
        fair = mid + 0.25 * spread * (0.5 * flow + 0.5 * book_imb)
        inv_skew = inv * max(spread, 2 * tick) * 1.5
        fair -= inv_skew

        half = max(tick, 0.5 * spread * (0.6 + 0.4 * min(vol_ratio, 2.0)))
        half = min(half, max(spread, 2 * tick))

        bid_px = self._rp(math.floor((fair - half) / tick + 1e-9) * tick)
        ask_px = self._rp(math.ceil((fair + half) / tick - 1e-9) * tick)

        # step inside when the spread is wide enough; never cross passively
        if spread >= 3 * tick - 1e-9:
            bid_px = max(bid_px, self._rp(best_bid + tick)) if pos <= 0 else bid_px
            ask_px = min(ask_px, self._rp(best_ask - tick)) if pos >= 0 else ask_px
        bid_px = min(bid_px, self._rp(best_ask - tick))
        ask_px = max(ask_px, self._rp(best_bid + tick))
        if ask_px <= bid_px:
            ask_px = self._rp(bid_px + tick)

        # sizes: smaller on the side that adds inventory
        buy_sz = self.base_size * (1.0 - max(0.0, inv) * 1.6)
        sell_sz = self.base_size * (1.0 + min(0.0, inv) * 1.6)
        if pos < 0:
            buy_sz += min(-pos, self.max_qty) * 0.5
        if pos > 0:
            sell_sz += min(pos, self.max_qty) * 0.5
        buy_q = self._cap_buy(int(round(buy_sz)), pos)
        sell_q = self._cap_sell(int(round(sell_sz)), pos)
        if pos >= self.soft_limit:
            buy_q = 0
        if pos <= -self.soft_limit:
            sell_q = 0

        # second layer one tick back for depth on the reducing side
        if buy_q > 0:
            orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": buy_q})
        if sell_q > 0:
            orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": sell_q})
        if pos > 0:
            q2 = self._cap_sell(min(pos, self.base_size), pos - sell_q)
            if q2 > 0:
                orders.append({"side": "sell", "type": "limit", "price": self._rp(ask_px + tick), "qty": q2})
        elif pos < 0:
            q2 = self._cap_buy(min(-pos, self.base_size), pos + buy_q)
            if q2 > 0:
                orders.append({"side": "buy", "type": "limit", "price": self._rp(bid_px - tick), "qty": q2})

        # --- inventory is the enemy: hard shed when large ---
        if abs(pos) > self.soft_limit:
            q = int(min(abs(pos) - int(self.soft_limit) + 2, self.max_qty))
            side = "sell" if pos > 0 else "buy"
            orders.append({"side": side, "type": "market", "qty": q})

        # --- idle: get the book moving ---
        elif self.idle >= 2:
            if pos != 0:
                q = int(min(abs(pos), 3))
                side = "sell" if pos > 0 else "buy"
                orders.append({"side": side, "type": "market", "qty": q})
            else:
                # lean small with book pressure, take the touch, then quote it back out
                d = 1 if (book_imb + flow) > 0 else (-1 if (book_imb + flow) < 0 else self.flip)
                self.flip = -self.flip
                if d > 0:
                    orders.append({"side": "buy", "type": "limit", "price": self._rp(best_ask), "qty": 2})
                else:
                    orders.append({"side": "sell", "type": "limit", "price": self._rp(best_bid), "qty": 2})

        return orders[: self.max_orders]
