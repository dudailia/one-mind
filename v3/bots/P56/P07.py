import math
import numpy as np


class Strategy:
    """
    Pit local, own account. No news wire here, so the tape is the news:
    a move far too big for recent noise is the "figure".
      WATCH - scratch for ticks in small size, wait for the number
      SPIKE - number's out, everyone hits at once; let the first rush stall
      FADE  - first print is always wrong: lean against it, big
      WAIT  - fade paid, now see what the second move wants to be
      RIDE  - second move confirmed: full size, trailing stop
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        self.mids = []
        self.var = None
        self.warmup = 30

        self.state = "WATCH"
        self.age = 0
        self.cooldown = 0

        self.dir = 0          # direction of the first spike
        self.origin = 0.0     # price before the number
        self.extreme = 0.0    # furthest print of the spike
        self.size = 0.0       # spike size
        self.sig = self.tick  # noise level before the number
        self.stall = 0
        self.pivot = 0.0      # end of the retracement

        self.ride_dir = 0
        self.ride_best = 0.0
        self.since_best = 0

        self.event_equity = 0.0
        self.losers = 0

    # ---------- reading the pit ----------

    def _sigma(self):
        if self.var is None:
            return self.tick
        return max(math.sqrt(self.var), 0.5 * self.tick)

    def _update_noise(self, mid):
        if self.mids:
            d = mid - self.mids[-1]
            if self.var is None:
                self.var = max(d * d, self.tick ** 2)
            else:
                # clip shocks so the number itself doesn't become "normal"
                cap = 3.0 * self._sigma()
                d = max(-cap, min(cap, d))
                a = 0.03 if self.state == "WATCH" else 0.01
                self.var = (1 - a) * self.var + a * d * d
        self.mids.append(mid)
        if len(self.mids) > 200:
            self.mids = self.mids[-100:]

    def _flow(self, obs, n=10):
        v = list(obs.get("trade_volumes") or [])[-n:]
        gross = sum(abs(x) for x in v)
        return sum(v) / gross if gross > 0 else 0.0

    def _find_spike(self, mid, spread):
        sigma = self._sigma()
        floor = max(4 * self.tick, 1.5 * spread)
        best = None
        for k in (1, 2, 4, 7, 12):
            if len(self.mids) <= k:
                break
            ref = self.mids[-1 - k]
            move = mid - ref
            score = abs(move) / (sigma * math.sqrt(k))
            if abs(move) >= floor and score > 3.6:
                if best is None or score > best[0]:
                    best = (score, move, ref)
        return best

    # ---------- bookkeeping ----------

    def _go_state(self, name):
        self.state = name
        self.age = 0

    def _start_ride(self, d, mid):
        self.ride_dir = d
        self.ride_best = mid
        self.since_best = 0
        self._go_state("RIDE")

    def _finish(self, equity):
        if equity < self.event_equity - 1e-9:
            self.losers += 1
        elif equity > self.event_equity + 1e-9:
            self.losers = 0
        self.cooldown = 12
        self._go_state("WATCH")

    def _full_size(self):
        # three wrong on the trot: trade half size until one pays
        return self.max_pos // 2 if self.losers >= 3 else self.max_pos

    # ---------- execution ----------

    def _slice(self, orders, side, qty, price):
        qty = int(qty)
        while qty > 0 and len(orders) < self.max_orders:
            q = min(qty, self.max_qty)
            orders.append({"side": side, "type": "limit",
                           "price": round(price, 2), "qty": int(q)})
            qty -= q

    def _hit(self, target, pos, bid, ask, limit=50, slip=4):
        """Cross the spread, with a cap on how far we chase."""
        orders = []
        need = int(target) - pos
        q = min(abs(need), limit)
        if need > 0:
            self._slice(orders, "buy", q, ask + slip * self.tick)
        elif need < 0:
            self._slice(orders, "sell", q,
                        max(self.tick, bid - slip * self.tick))
        return orders

    def _work(self, target, pos, bid, ask, limit=20):
        """Work it on our own side of the market, improving if there's room."""
        orders = []
        need = int(target) - pos
        q = min(abs(need), limit)
        room = (ask - bid) > 1.5 * self.tick
        if need > 0:
            self._slice(orders, "buy", q, bid + (self.tick if room else 0.0))
        elif need < 0:
            self._slice(orders, "sell", q, ask - (self.tick if room else 0.0))
        return orders

    def _lean(self, target, pos, bid, ask):
        """Fade entry: hit some now, offer the rest into the late crowd."""
        need = int(target) - pos
        if need == 0:
            return []
        total = min(abs(need), 50)
        now = min(total, 20)
        rest = total - now
        near = rest // 2
        far = rest - near
        orders = []
        if need > 0:
            self._slice(orders, "buy", now, ask + self.tick)
            self._slice(orders, "buy", near, bid)
            self._slice(orders, "buy", far, max(self.tick, bid - 2 * self.tick))
        else:
            self._slice(orders, "sell", now, max(self.tick, bid - self.tick))
            self._slice(orders, "sell", near, ask)
            self._slice(orders, "sell", far, ask + 2 * self.tick)
        return orders

    def _scalp(self, pos, bid, ask, spread):
        """Dead market between figures: small size, scratch for ticks."""
        if abs(pos) > 10:
            return self._hit(0, pos, bid, ask, limit=30)
        if spread < 2.5 * self.tick or self._sigma() > spread:
            return self._work(0, pos, bid, ask)
        orders = []
        b, a = bid + self.tick, ask - self.tick
        if b >= a - 0.5 * self.tick:
            b, a = bid, ask
        buy_q = 3 + max(0, -pos) if pos < 9 else 0
        sell_q = 3 + max(0, pos) if pos > -9 else 0
        self._slice(orders, "buy", min(buy_q, self.max_qty), b)
        self._slice(orders, "sell", min(sell_q, self.max_qty), a)
        return orders

    # ---------- main loop ----------

    def on_tick(self, obs: dict) -> list:
        mid = obs.get("mid")
        bid = obs.get("best_bid")
        ask = obs.get("best_ask")
        if mid is None or bid is None or ask is None:
            return []
        mid, bid, ask = float(mid), float(bid), float(ask)
        if not (math.isfinite(mid) and math.isfinite(bid)
                and math.isfinite(ask)) or bid <= 0 or ask <= bid:
            return []

        pos = int(obs.get("position", 0))
        equity = float(obs.get("cash", 0.0)) + pos * mid
        spread = ask - bid
        flow = self._flow(obs)

        self._update_noise(mid)
        self.age += 1

        if self.state == "WATCH":
            if self.cooldown > 0:
                self.cooldown -= 1
                return self._hit(0, pos, bid, ask) if pos else []
            if len(self.mids) < self.warmup:
                return []
            spike = self._find_spike(mid, spread)
            if spike is None:
                return self._scalp(pos, bid, ask, spread)
            _, move, ref = spike
            self.dir = 1 if move > 0 else -1
            self.origin = ref
            self.extreme = mid
            self.size = abs(move)
            self.sig = self._sigma()
            self.stall = 0
            self.event_equity = equity
            self._go_state("SPIKE")
            # caught the wrong way with a scalp: get out now
            return self._hit(0, pos, bid, ask) if pos * self.dir < 0 else []

        if self.state == "SPIKE":
            return self._on_spike(mid, bid, ask, pos, flow, equity)
        if self.state == "FADE":
            return self._on_fade(mid, bid, ask, pos, flow, equity)
        if self.state == "WAIT":
            return self._on_wait(mid, bid, ask, pos, flow, equity)
        return self._on_ride(mid, bid, ask, pos, flow, equity)

    def _on_spike(self, mid, bid, ask, pos, flow, equity):
        d = self.dir
        if (mid - self.extreme) * d > 0:
            self.extreme = mid
            self.size = abs(self.extreme - self.origin)
            self.stall = 0
        else:
            self.stall += 1

        back = (self.extreme - mid) * d
        if back > 0.5 * self.size:
            # snapped back before we got set; don't chase, play the second move
            self.pivot = mid
            self._go_state("WAIT")
            return self._hit(0, pos, bid, ask)

        tired = self.stall >= 2 and flow * d < 0.6
        turned = back >= max(self.tick, 0.12 * self.size)
        if tired or turned or self.stall >= 4:
            self._go_state("FADE")
            return self._lean(-d * int(0.5 * self._full_size()), pos, bid, ask)

        if self.age > 30:
            # never paused for breath: that's a trend, not a first print
            self._start_ride(d, mid)
            return self._hit(d * int(0.5 * self._full_size()), pos, bid, ask)
        return []

    def _on_fade(self, mid, bid, ask, pos, flow, equity):
        d = self.dir
        beyond = (mid - self.extreme) * d
        stop = max(0.3 * self.size, 2.0 * self.sig, 2 * self.tick)

        if beyond > stop:
            # wrong. Through the high with buyers behind it is the second move
            if flow * d > 0.1:
                self._start_ride(d, mid)
                return self._hit(d * int(0.6 * self._full_size()), pos,
                                 bid, ask, limit=100, slip=6)
            self._finish(equity)
            return self._hit(0, pos, bid, ask, limit=100, slip=6)

        retrace = -beyond / max(self.size, self.tick)
        if retrace >= 0.5:
            self.pivot = mid
            self._go_state("WAIT")
            return self._hit(0, pos, bid, ask, limit=100)

        if self.age > 50:
            # should have come back by now; scratch it
            self.pivot = mid
            self._go_state("WAIT")
            return self._hit(0, pos, bid, ask)

        full = self._full_size()
        if retrace > 0.33:
            # paying: no more adding, take some off
            keep = min(abs(pos), int(0.5 * full))
            return self._work(-d * keep, pos, bid, ask)
        # lean harder once the crowd's flow dries up
        frac = 0.85 if (self.age >= 2 and flow * d < 0.25) else 0.5
        want = max(int(frac * full), abs(pos) if pos * d < 0 else 0)
        return self._lean(-d * want, pos, bid, ask)

    def _on_wait(self, mid, bid, ask, pos, flow, equity):
        d = self.dir
        if (mid - self.pivot) * d < 0:
            self.pivot = mid

        turn = (mid - self.pivot) * d
        need = max(0.25 * self.size, 2.0 * self.sig, 2 * self.tick)
        through = (self.origin - mid) * d

        if turn > need and flow * d > 0.1:
            # held the pullback and going again: the real move
            self._start_ride(d, mid)
            return self._hit(d * self._full_size(), pos, bid, ask)

        if (through > max(0.15 * self.size, 1.5 * self.sig)
                and flow * d < -0.1):
            # straight back through where it started: number was a dud
            self._start_ride(-d, mid)
            return self._hit(-d * self._full_size(), pos, bid, ask)

        if self.age > 70:
            self._finish(equity)
        return self._hit(0, pos, bid, ask) if pos else []

    def _on_ride(self, mid, bid, ask, pos, flow, equity):
        r = self.ride_dir
        if (mid - self.ride_best) * r > 0:
            self.ride_best = mid
            self.since_best = 0
        else:
            self.since_best += 1

        give = (self.ride_best - mid) * r
        trail = max(0.35 * self.size, 3.0 * self.sig, 3 * self.tick)
        if give > trail or self.since_best > 40 or self.age > 250:
            self._finish(equity)
            return self._hit(0, pos, bid, ask, limit=100, slip=6)

        full = self._full_size()
        if self.age <= 8 and give < 0.5 * trail and flow * r > -0.2:
            return self._hit(r * full, pos, bid, ask, limit=40, slip=2)

        if self.since_best > 20 and flow * r < -0.3 and abs(pos) > full // 2:
            # gone quiet and they're leaning on it: bank half
            return self._work(r * (full // 2), pos, bid, ask)

        if pos * r < 0:
            return self._hit(0, pos, bid, ask, limit=100)
        return []
