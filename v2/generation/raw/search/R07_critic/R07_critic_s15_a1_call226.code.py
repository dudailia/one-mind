# Strategy: Adaptive Kalman local-linear-trend tracker that fuses each step's mid and the volume-weighted price of newly printed trades into a level-plus-slope state estimate (with innovation-driven process-noise inflation), follows the volatility-normalized slope, fades transient deviations of mid from the filtered level, and leans against price as it nears the exchange's 5% reference-price band.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_q = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # Kalman state: [level, slope]
        self.x = None
        self.P = None
        self.sigma2 = None          # EWMA variance of one-step mid changes
        self.nis = 1.0              # EWMA normalized innovation squared
        self.last_mid = None

        # trade tape tracking
        self.prev_prices = []
        self.prev_vols = []
        self.avg_trade_vol = None

        # reference-price estimate (per-step VWAPs over ~300 steps)
        self.ref_hist = []
        self.ref_sum = 0.0

        self.last_pos = 0
        self.idle = 0
        self.horizon = 20.0

    # ---------- helpers ----------
    def _new_trades(self, prices, vols):
        pp, pv = self.prev_prices, self.prev_vols
        n_prev, n_cur = len(pp), len(prices)
        overlap = 0
        kmax = min(n_prev, n_cur)
        for k in range(kmax, 0, -1):
            ok = True
            off = n_prev - k
            for i in range(k):
                if pp[off + i] != prices[i] or pv[off + i] != vols[i]:
                    ok = False
                    break
            if ok:
                overlap = k
                break
        if n_prev == 0:
            overlap = 0
        return prices[overlap:], vols[overlap:]

    def _round(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    def _kalman_update(self, z, R):
        x, P = self.x, self.P
        y = z - x[0]
        S = P[0, 0] + R
        if S <= 0:
            return 0.0
        K0 = P[0, 0] / S
        K1 = P[1, 0] / S
        x[0] += K0 * y
        x[1] += K1 * y
        p00, p01, p10, p11 = P[0, 0], P[0, 1], P[1, 0], P[1, 1]
        P[0, 0] = (1 - K0) * p00
        P[0, 1] = (1 - K0) * p01
        P[1, 0] = p10 - K1 * p00
        P[1, 1] = p11 - K1 * p01
        return y * y / S

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        orders = []
        try:
            pos = int(obs.get("position", 0))
            best_bid = obs.get("best_bid")
            best_ask = obs.get("best_ask")
            mid = obs.get("mid")
            if mid is None or not np.isfinite(mid) or mid <= 0:
                if best_bid and best_ask and best_bid > 0 and best_ask > 0:
                    mid = 0.5 * (best_bid + best_ask)
                elif self.last_mid is not None:
                    mid = self.last_mid
                else:
                    return []
            mid = float(mid)
            spread = obs.get("spread")
            if spread is None or not np.isfinite(spread) or spread <= 0:
                spread = 2 * self.tick
            spread = float(spread)
            if not best_bid or best_bid <= 0:
                best_bid = mid - spread / 2
            if not best_ask or best_ask <= 0:
                best_ask = mid + spread / 2

            # ----- new trades on tape -----
            prices = list(obs.get("trade_prices", []) or [])
            vols = list(obs.get("trade_volumes", []) or [])
            m = min(len(prices), len(vols))
            prices, vols = prices[-m:] if m else [], vols[-m:] if m else []
            new_p, new_v = self._new_trades(prices, vols)
            self.prev_prices, self.prev_vols = prices, vols

            vwap_new, vol_new = None, 0.0
            if new_p:
                av = np.abs(np.asarray(new_v, dtype=float))
                tot = float(av.sum())
                if tot > 0:
                    vwap_new = float(np.dot(np.asarray(new_p, dtype=float), av) / tot)
                    vol_new = tot
                    if self.avg_trade_vol is None:
                        self.avg_trade_vol = tot
                    else:
                        self.avg_trade_vol = 0.95 * self.avg_trade_vol + 0.05 * tot

            # reference price estimate
            step_ref = vwap_new if vwap_new is not None else (
                self.ref_hist[-1] if self.ref_hist else mid)
            self.ref_hist.append(step_ref)
            self.ref_sum += step_ref
            if len(self.ref_hist) > 300:
                self.ref_sum -= self.ref_hist.pop(0)
            ref = self.ref_sum / len(self.ref_hist)

            # ----- volatility -----
            if self.last_mid is not None:
                d = mid - self.last_mid
                if self.sigma2 is None:
                    self.sigma2 = max(d * d, (self.tick ** 2))
                else:
                    self.sigma2 = 0.97 * self.sigma2 + 0.03 * d * d
            if self.sigma2 is None:
                self.sigma2 = max((spread / 2) ** 2, self.tick ** 2)
            self.sigma2 = max(self.sigma2, 0.25 * self.tick ** 2)
            self.last_mid = mid
            sig2 = self.sigma2

            # ----- Kalman predict -----
            if self.x is None:
                self.x = np.array([mid, 0.0])
                self.P = np.array([[sig2 * 4, 0.0], [0.0, sig2 * 0.05]])
            inflate = min(max(self.nis, 0.5), 4.0)
            qL = 0.4 * sig2 * inflate
            qS = 0.0015 * sig2 * inflate
            x, P = self.x, self.P
            x[0] = x[0] + x[1]
            p00 = P[0, 0] + P[0, 1] + P[1, 0] + P[1, 1] + qL
            p01 = P[0, 1] + P[1, 1]
            p10 = P[1, 0] + P[1, 1]
            p11 = P[1, 1] + qS
            P[0, 0], P[0, 1], P[1, 0], P[1, 1] = p00, p01, p10, p11

            # ----- Kalman update: mid, then tape VWAP -----
            R_mid = 0.6 * sig2 + (spread / 2) ** 2
            nis1 = self._kalman_update(mid, R_mid)
            if vwap_new is not None:
                avgv = self.avg_trade_vol if self.avg_trade_vol else vol_new
                w = vol_new / max(avgv, 1e-9)
                R_tr = (0.8 * sig2 + (spread / 2) ** 2) * 1.5 / (0.5 + min(w, 4.0))
                self._kalman_update(vwap_new, R_tr)
            self.nis = 0.95 * self.nis + 0.05 * min(nis1, 25.0)

            level, slope = float(self.x[0]), float(self.x[1])
            sd = math.sqrt(sig2)

            # ----- signals -----
            H = self.horizon
            trend_sig = slope * math.sqrt(H) / sd          # vol-normalized projected drift
            slope_t = slope / math.sqrt(max(self.P[1, 1], 1e-12))
            conf = min(1.0, abs(slope_t) / 2.0)
            trend = math.tanh(1.2 * trend_sig) * (0.5 + 0.5 * conf)

            dev = (mid - level) / sd
            revert = math.tanh(0.6 * dev)

            dref = (mid - ref) / ref if ref > 0 else 0.0
            anchor = 0.0
            if abs(dref) > 0.025:
                anchor = math.copysign(min((abs(dref) - 0.025) / 0.02, 1.5), dref)
            # dampen trend pushing into the band edge
            if abs(dref) > 0.035 and trend * dref > 0:
                trend *= max(0.0, 1.0 - (abs(dref) - 0.035) / 0.01)

            warm = min(1.0, (obs.get("step", 0) + 1) / 30.0)
            raw = warm * (0.85 * trend - 0.35 * revert) - 0.6 * anchor
            raw = max(-1.0, min(1.0, raw))
            target = int(round(self.max_pos * raw))
            target = max(-self.max_pos, min(self.max_pos, target))

            # ----- execution -----
            if pos != self.last_pos:
                self.idle = 0
            else:
                self.idle += 1
            self.last_pos = pos

            gap = target - pos
            n_left = self.max_orders

            def clip_buy(q):
                return max(0, min(q, self.max_q, self.max_pos - pos))

            def clip_sell(q):
                return max(0, min(q, self.max_q, self.max_pos + pos))

            improve = spread > 2.5 * self.tick
            bid_px = self._round(best_bid + (self.tick if improve else 0.0))
            ask_px = self._round(best_ask - (self.tick if improve else 0.0))
            if bid_px >= ask_px:
                bid_px, ask_px = self._round(best_bid), self._round(best_ask)

            if abs(gap) >= 3 or (abs(gap) >= 1 and self.idle >= 2):
                mq = abs(gap) if abs(gap) < 3 else min(abs(gap), self.max_q)
                if abs(gap) < 3:
                    mq = 1
                if gap > 0:
                    q = clip_buy(mq)
                    if q > 0:
                        orders.append({"side": "buy", "type": "market", "qty": q})
                else:
                    q = clip_sell(mq)
                    if q > 0:
                        orders.append({"side": "sell", "type": "market", "qty": q})
                n_left -= len(orders)
                rem = abs(gap) - mq
                if rem > 0 and n_left > 0:
                    if gap > 0:
                        q = clip_buy(min(rem, self.max_q))
                        if q > 0:
                            orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": q})
                    else:
                        q = clip_sell(min(rem, self.max_q))
                        if q > 0:
                            orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": q})
            elif abs(gap) >= 1:
                if gap > 0:
                    q = clip_buy(abs(gap))
                    if q > 0:
                        orders.append({"side": "buy", "type": "limit", "price": bid_px, "qty": q})
                else:
                    q = clip_sell(abs(gap))
                    if q > 0:
                        orders.append({"side": "sell", "type": "limit", "price": ask_px, "qty": q})
            else:
                # on target: light two-sided passive quotes keep us active
                qb, qs = clip_buy(2), clip_sell(2)
                if qb > 0:
                    orders.append({"side": "buy", "type": "limit", "price": self._round(best_bid), "qty": qb})
                if qs > 0:
                    orders.append({"side": "sell", "type": "limit", "price": self._round(best_ask), "qty": qs})
                if self.idle >= 3:
                    # nudge position slightly in the direction of the signal
                    if raw >= 0 and clip_buy(1) > 0:
                        orders.append({"side": "buy", "type": "market", "qty": 1})
                    elif clip_sell(1) > 0:
                        orders.append({"side": "sell", "type": "market", "qty": 1})

            return orders[: self.max_orders]
        except Exception:
            return []
