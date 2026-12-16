# Strategy: Auction-market-profile trader that builds fast and slow decayed volume-at-price profiles from the tape, derives the point of control and 70% value area, fades probes outside value that the market rejects, follows breakouts that are accepted by a migrating fast profile, rotates toward the POC inside value, and executes with skewed passive quotes plus market orders.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.maxp = int(params.get("max_position", 100))
        self.maxq = int(params.get("max_order_qty", 10))
        self.maxo = int(params.get("max_orders_per_tick", 10))
        self.prev_p = []
        self.prev_v = []
        self.slow = {}
        self.fast = {}
        self.ds = 0.996
        self.df = 0.965
        self.binw = None
        self.flow = 0.0
        self.absflow = 1e-9
        self.tgt_ema = 0.0
        self.last_pos = None
        self.idle = 0
        self.alt = 1
        self.n = 0

    # ---------- helpers ----------
    def _rt(self, x):
        return round(round(x / self.tick) * self.tick, 2)

    def _new_trades(self, p, v):
        m = len(self.prev_p)
        n = len(p)
        if m == 0:
            return list(range(n))
        for s in range(0, m + 1):
            L = m - s
            if L > n:
                continue
            if self.prev_p[s:] == p[:L] and self.prev_v[s:] == v[:L]:
                return list(range(L, n))
        return list(range(n))

    def _decay(self, prof, d):
        dead = []
        for k in prof:
            prof[k] *= d
            if prof[k] < 1e-3:
                dead.append(k)
        for k in dead:
            del prof[k]

    def _value_area(self, prof):
        if not prof:
            return None
        keys = sorted(prof.keys())
        vols = [prof[k] for k in keys]
        total = sum(vols)
        if total <= 0:
            return None
        ip = int(np.argmax(vols))
        lo = hi = ip
        acc = vols[ip]
        target = 0.7 * total
        while acc < target and (lo > 0 or hi < len(keys) - 1):
            left = vols[lo - 1] if lo > 0 else -1.0
            right = vols[hi + 1] if hi < len(keys) - 1 else -1.0
            if right >= left:
                hi += 1
                acc += vols[hi]
            else:
                lo -= 1
                acc += vols[lo]
        bw = self.binw
        poc = keys[ip] * bw
        val = keys[lo] * bw - 0.5 * bw
        vah = keys[hi] * bw + 0.5 * bw
        return poc, val, vah, total

    def _frac_beyond(self, prof, level, above):
        tot = 0.0
        part = 0.0
        bw = self.binw
        for k, w in prof.items():
            tot += w
            px = k * bw
            if (above and px > level) or ((not above) and px < level):
                part += w
        return part / tot if tot > 0 else 0.0

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._tick(obs)
        except Exception:
            return []

    def _tick(self, obs):
        self.n += 1
        tick = self.tick
        mid = float(obs.get("mid", 0.0))
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        if bb is None or ba is None or not np.isfinite(bb) or not np.isfinite(ba) or bb <= 0 or ba <= 0:
            if mid > 0:
                bb, ba = mid - tick, mid + tick
            else:
                return []
        bb = float(bb)
        ba = float(ba)
        if mid <= 0:
            mid = 0.5 * (bb + ba)
        pos = int(obs.get("position", 0))

        if self.binw is None:
            self.binw = max(tick, round(mid * 0.0005 / tick) * tick)

        # activity tracking
        if self.last_pos is None or pos != self.last_pos:
            self.idle = 0
        else:
            self.idle += 1
        self.last_pos = pos

        # tape ingestion
        p = [float(x) for x in obs.get("trade_prices", [])]
        v = [float(x) for x in obs.get("trade_volumes", [])]
        nn = min(len(p), len(v))
        p, v = p[:nn], v[:nn]
        new_idx = self._new_trades(p, v)
        self.prev_p, self.prev_v = p, v

        self._decay(self.slow, self.ds)
        self._decay(self.fast, self.df)
        sflow = 0.0
        aflow = 0.0
        bw = self.binw
        for i in new_idx:
            k = int(round(p[i] / bw))
            w = abs(v[i])
            if w <= 0:
                continue
            self.slow[k] = self.slow.get(k, 0.0) + w
            self.fast[k] = self.fast.get(k, 0.0) + w
            sflow += v[i]
            aflow += w
        self.flow = 0.8 * self.flow + 0.2 * sflow
        self.absflow = 0.8 * self.absflow + 0.2 * aflow
        f = self.flow / (self.absflow + 1e-9)
        f = max(-1.0, min(1.0, f))

        # profile signal
        sig = 0.0
        va = self._value_area(self.slow)
        vf = self._value_area(self.fast)
        if va is not None and vf is not None and self.n > 25 and va[3] > 20:
            poc_s, val_s, vah_s, _ = va
            poc_f = vf[0]
            width = max(vah_s - val_s, 2 * bw, 4 * tick)
            half = 0.5 * width
            z = (mid - poc_s) / half
            mig = max(-2.0, min(2.0, (poc_f - poc_s) / half))
            if mid > vah_s:
                acc_up = self._frac_beyond(self.fast, vah_s, True)
                if acc_up > 0.35 and mig > 0.3 and f > -0.3:
                    sig = min(1.0, 0.45 + 0.5 * acc_up + 0.3 * max(0.0, f))
                else:
                    ext = min(1.5, max(0.0, z - 1.0))
                    sig = -(0.45 + 0.4 * ext) * (1.0 - 0.7 * acc_up)
                    sig -= 0.25 * max(0.0, -f)
            elif mid < val_s:
                acc_dn = self._frac_beyond(self.fast, val_s, False)
                if acc_dn > 0.35 and mig < -0.3 and f < 0.3:
                    sig = -min(1.0, 0.45 + 0.5 * acc_dn + 0.3 * max(0.0, -f))
                else:
                    ext = min(1.5, max(0.0, -z - 1.0))
                    sig = (0.45 + 0.4 * ext) * (1.0 - 0.7 * acc_dn)
                    sig += 0.25 * max(0.0, f)
            else:
                sig = -0.6 * max(-1.0, min(1.0, z)) + 0.25 * max(-1.0, min(1.0, mig))
            sig = max(-1.0, min(1.0, sig))
        self.tgt_ema = 0.7 * self.tgt_ema + 0.3 * sig
        target = int(round(self.tgt_ema * self.maxp))
        target = max(-self.maxp, min(self.maxp, target))
        diff = target - pos

        orders = []
        mkt_buy = 0
        mkt_sell = 0

        # aggressive catch-up
        if abs(diff) >= 8:
            q = min(self.maxq, abs(diff) - 4)
            if diff > 0:
                mkt_buy = q
            else:
                mkt_sell = q
        elif self.idle >= 2:
            if diff != 0:
                q = max(1, min(abs(diff), 3))
                if diff > 0:
                    mkt_buy = q
                else:
                    mkt_sell = q
            else:
                if pos > 0:
                    mkt_sell = 1
                elif pos < 0:
                    mkt_buy = 1
                else:
                    if self.alt > 0:
                        mkt_buy = 1
                    else:
                        mkt_sell = 1
                    self.alt = -self.alt

        mkt_buy = max(0, min(mkt_buy, self.maxp - pos))
        mkt_sell = max(0, min(mkt_sell, self.maxp + pos))
        if mkt_buy > 0:
            orders.append({"side": "buy", "type": "market", "qty": int(mkt_buy)})
        if mkt_sell > 0:
            orders.append({"side": "sell", "type": "market", "qty": int(mkt_sell)})

        # passive skewed quotes
        spread_ticks = int(round((ba - bb) / tick))
        if spread_ticks >= 2:
            bid_px = self._rt(bb + tick)
            ask_px = self._rt(ba - tick)
            if ask_px <= bid_px:
                bid_px = self._rt(bb)
                ask_px = self._rt(ba)
        else:
            bid_px = self._rt(bb)
            ask_px = self._rt(ba)

        eff_pos = pos + mkt_buy - mkt_sell
        rem = target - eff_pos
        buy_q = int(max(0, min(self.maxq, round(3 + rem / 4.0))))
        sell_q = int(max(0, min(self.maxq, round(3 - rem / 4.0))))
        buy_q = max(0, min(buy_q, self.maxp - eff_pos))
        sell_q = max(0, min(sell_q, self.maxp + eff_pos))

        if buy_q > 0 and mkt_sell == 0 and len(orders) < self.maxo:
            orders.append({"side": "buy", "type": "limit", "price": float(bid_px), "qty": buy_q})
        if sell_q > 0 and mkt_buy == 0 and len(orders) < self.maxo:
            orders.append({"side": "sell", "type": "limit", "price": float(ask_px), "qty": sell_q})

        return orders[: self.maxo]
