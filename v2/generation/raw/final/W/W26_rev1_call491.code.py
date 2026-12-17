# Strategy: Volume-clock trend trader that rebuilds the newly printed trades each step, samples price in volume time (VWAP bars that close after an adaptive amount of traded shares), measures the slow t-stat trend of the last dozen volume bars, strips out via rolling ridge regression everything explained by the short-horizon 3-step move, the trade-VWAP stretch and the fast/slow EMA spread, and works toward the residual signal with passive touch quotes plus small market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.prev_trades = None
        self.vol_rate = None          # EW mean of new traded shares per step
        self.bar_vol = 0.0
        self.bar_pv = 0.0
        self.bars = []                # closed volume-bar VWAPs
        self.max_bars = 12
        self.bar_dvar = None          # EW variance of bar-to-bar VWAP changes
        self.bar_signal = 0.0

        self.mids = []
        self.prev_mid = None
        self.var1 = None
        self.ema_f = None
        self.ema_s = None

        # EW regression moments (features: 1, z3, stretch, ema spread)
        self.nf = 4
        self.Sxx = np.eye(self.nf) * 1e-3
        self.Sxy = np.zeros(self.nf)
        self.res_var = 1.0
        self.reg_lam = 0.99

        self.target_s = 0.0
        self.last_pos = 0
        self.idle = 0
        self.n = 0

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _add(self, orders, o):
        if len(orders) < self.max_orders and int(o.get("qty", 0)) > 0:
            orders.append(o)

    def _new_trades(self, cur):
        prev = self.prev_trades
        self.prev_trades = cur
        if prev is None:
            return []
        if not cur:
            return []
        m = min(len(prev), len(cur))
        for k in range(m, 0, -1):
            if prev[len(prev) - k:] == cur[:k]:
                return cur[k:]
        return cur

    def _update_bars(self, new):
        step_vol = 0.0
        for p, v in new:
            a = abs(v)
            if a <= 0:
                continue
            step_vol += a
        if self.vol_rate is None:
            self.vol_rate = max(step_vol, 1.0)
        else:
            self.vol_rate = 0.98 * self.vol_rate + 0.02 * step_vol
        bar_size = max(5.0, 8.0 * self.vol_rate)

        closed = False
        for p, v in new:
            a = abs(v)
            if a <= 0:
                continue
            self.bar_vol += a
            self.bar_pv += a * p
            if self.bar_vol >= bar_size:
                vw = self.bar_pv / self.bar_vol
                if self.bars:
                    d = vw - self.bars[-1]
                    if self.bar_dvar is None:
                        self.bar_dvar = max(d * d, (self.tick) ** 2)
                    else:
                        self.bar_dvar = 0.9 * self.bar_dvar + 0.1 * max(d * d, (0.5 * self.tick) ** 2)
                self.bars.append(vw)
                if len(self.bars) > self.max_bars:
                    self.bars.pop(0)
                self.bar_vol = 0.0
                self.bar_pv = 0.0
                closed = True

        if closed and len(self.bars) >= 6 and self.bar_dvar is not None:
            y = np.array(self.bars, dtype=float)
            nb = len(y)
            x = np.arange(nb, dtype=float)
            x -= x.mean()
            b = float(np.dot(x, y - y.mean()) / max(np.dot(x, x), 1e-12))
            move = b * (nb - 1)
            scale = math.sqrt(self.bar_dvar * (nb - 1)) + 1e-9
            self.bar_signal = max(-4.0, min(4.0, move / scale))

    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            pos = int(obs.get("position", 0))
            best_bid = float(obs.get("best_bid", 0.0) or 0.0)
            best_ask = float(obs.get("best_ask", 0.0) or 0.0)
            mid = float(obs.get("mid", 0.0) or 0.0)
            if mid <= 0 or not math.isfinite(mid):
                if best_bid > 0 and best_ask > 0:
                    mid = 0.5 * (best_bid + best_ask)
                else:
                    return []

            if pos != self.last_pos:
                self.idle = 0
            else:
                self.idle += 1
            self.last_pos = pos
            self.n += 1

            tp = obs.get("trade_prices") or []
            tv = obs.get("trade_volumes") or []
            k = min(len(tp), len(tv))
            cur = [(float(tp[len(tp) - k + i]), float(tv[len(tv) - k + i])) for i in range(k)]
            new = self._new_trades(cur)
            self._update_bars(new)

            # short-horizon / trend features to be regressed out
            if self.prev_mid is None:
                self.prev_mid = mid
                self.var1 = (2 * self.tick) ** 2
                self.ema_f = mid
                self.ema_s = mid
            d1 = mid - self.prev_mid
            self.prev_mid = mid
            self.var1 = 0.97 * self.var1 + 0.03 * max(d1 * d1, (0.5 * self.tick) ** 2)
            vol = math.sqrt(self.var1)
            self.ema_f += (mid - self.ema_f) * (2.0 / 9.0)
            self.ema_s += (mid - self.ema_s) * (2.0 / 41.0)

            self.mids.append(mid)
            if len(self.mids) > 4:
                self.mids.pop(0)
            r3 = mid - self.mids[0]
            z3 = max(-4.0, min(4.0, r3 / (vol * math.sqrt(3.0) + 1e-12)))

            kk = min(20, k)
            stretch = 0.0
            if kk > 0:
                num = 0.0
                den = 0.0
                for p, v in cur[k - kk:]:
                    w = abs(v) if abs(v) > 0 else 1.0
                    num += w * p
                    den += w
                if den > 0:
                    stretch = max(-4.0, min(4.0, (mid - num / den) / (vol * 3.0 + 1e-12)))
            emas = max(-4.0, min(4.0, (self.ema_f - self.ema_s) / (vol * 3.0 + 1e-12)))

            f = np.array([1.0, z3, stretch, emas])
            s = self.bar_signal
            lam = self.reg_lam
            self.Sxx = lam * self.Sxx + (1 - lam) * np.outer(f, f)
            self.Sxy = lam * self.Sxy + (1 - lam) * f * s
            A = self.Sxx + np.eye(self.nf) * 1e-3
            try:
                beta = np.linalg.solve(A, self.Sxy)
            except Exception:
                beta = np.zeros(self.nf)
            resid = s - float(np.dot(beta, f))
            self.res_var = 0.98 * self.res_var + 0.02 * resid * resid
            zr = resid / math.sqrt(self.res_var + 1e-6)
            zr = max(-3.5, min(3.5, zr))

            warm = min(1.0, self.n / 60.0)
            raw_target = 60.0 * math.tanh(zr / 1.4) * warm
            self.target_s = 0.8 * self.target_s + 0.2 * raw_target
            target = int(round(max(-self.max_pos, min(self.max_pos, self.target_s))))

            gap = target - pos
            have_book = best_bid > 0 and best_ask > 0 and best_ask > best_bid
            wide = have_book and (best_ask - best_bid) > 1.5 * self.tick

            if abs(gap) >= 8 or (abs(gap) >= 1 and self.idle >= 2) or (abs(gap) >= 1 and not have_book):
                q = min(self.max_qty, max(1, abs(gap) // 2 if abs(gap) >= 8 else abs(gap)))
                side = "buy" if gap > 0 else "sell"
                self._add(orders, {"side": side, "type": "market", "qty": int(q)})
                rem = abs(gap) - q
                if rem > 0 and have_book:
                    px = best_bid if gap > 0 else best_ask
                    self._add(orders, {"side": side, "type": "limit",
                                       "price": self._round(px), "qty": int(min(self.max_qty, rem))})
            elif abs(gap) >= 1 and have_book:
                q = min(self.max_qty, abs(gap))
                if gap > 0:
                    px = best_bid + (self.tick if wide else 0.0)
                    self._add(orders, {"side": "buy", "type": "limit", "price": self._round(px), "qty": int(q)})
                else:
                    px = best_ask - (self.tick if wide else 0.0)
                    self._add(orders, {"side": "sell", "type": "limit", "price": self._round(px), "qty": int(q)})
                # small opposite-side quote to keep turning over inventory
                if gap > 0:
                    self._add(orders, {"side": "sell", "type": "limit", "price": self._round(best_ask + self.tick), "qty": 1})
                else:
                    self._add(orders, {"side": "buy", "type": "limit", "price": self._round(best_bid - self.tick), "qty": 1})
            elif have_book and self.idle >= 2:
                if pos > target or (pos == target and pos > 0):
                    side = "sell"
                elif pos < target or pos < 0:
                    side = "buy"
                else:
                    side = "buy" if zr >= 0 else "sell"
                self._add(orders, {"side": side, "type": "market", "qty": 1})
            elif have_book:
                self._add(orders, {"side": "buy", "type": "limit", "price": self._round(best_bid), "qty": 1})
                self._add(orders, {"side": "sell", "type": "limit", "price": self._round(best_ask), "qty": 1})
        except Exception:
            return []
        return orders
