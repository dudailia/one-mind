import math
import numpy as np


class Strategy:
    """
    Ex-pit Bund local, now on the screen.

    Habits carried from the pit to the screen:
      - Read the stack: size bid vs size offered tells you which way the next
        tick goes. Lean on the heavy side and get in front of it.
      - Watch the tape: who is hitting and who is lifting, right now.
      - Scalp ticks. Take one or two, scratch if it stalls, never sit on a loser.
      - Trade in clips and keep the book light. A local is flat by the bell.
      - When the spread opens up, step inside it and make the market yourself.
    """

    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))

        # A local's own risk box: well inside the exchange limit.
        self.risk_pos = min(self.max_pos, 40)
        self.clip = min(self.max_qty, 10)

        # Scalping parameters, in ticks.
        self.target_ticks = 2      # take two ticks when you can
        self.stop_ticks = 3        # three ticks against and you're out
        self.max_hold = 25         # steps; a scalp that goes nowhere gets scratched
        self.scratch_after = 10    # after this many steps, accept a scratch

        # Signal thresholds.
        self.imb_strong = 0.30
        self.imb_hit = 0.55
        self.flow_strong = 0.35

        # Position bookkeeping.
        self.last_pos = 0
        self.last_cash = None
        self.entry = None
        self.hold = 0
        self.cooldown = 0
        self.last_mid = None

    # ---------- helpers ----------
    def _rt(self, p):
        return round(round(p / self.tick) * self.tick, 2)

    @staticmethod
    def _ok(x):
        return x is not None and isinstance(x, (int, float)) and not math.isnan(x) and x > 0

    def _book_imbalance(self, bids, asks, depth=3):
        bq = 0.0
        aq = 0.0
        w = [1.0, 0.6, 0.35, 0.2, 0.1]
        for i, lvl in enumerate(bids[:depth]):
            bq += w[i] * float(lvl[1])
        for i, lvl in enumerate(asks[:depth]):
            aq += w[i] * float(lvl[1])
        tot = bq + aq
        if tot <= 0:
            return 0.0
        return (bq - aq) / tot

    def _tape_flow(self, vols, n=12):
        if not vols:
            return 0.0
        v = np.asarray(vols[-n:], dtype=float)
        tot = np.sum(np.abs(v))
        if tot <= 0:
            return 0.0
        # Recent prints count more: the pit always cared about the last trade most.
        w = np.linspace(0.5, 1.0, len(v))
        return float(np.sum(w * v) / np.sum(w * np.abs(v)))

    def _update_entry(self, pos, cash):
        if self.last_cash is None:
            self.last_cash = cash
            self.last_pos = pos
            if pos != 0 and self.entry is None and self.last_mid is not None:
                self.entry = self.last_mid
            return
        dpos = pos - self.last_pos
        dcash = cash - self.last_cash
        if dpos != 0:
            fill_px = -dcash / dpos if dpos != 0 else None
            if fill_px is None or not self._ok(fill_px):
                fill_px = self.last_mid
            old = self.last_pos
            if old == 0 or (old > 0) != (pos > 0) and pos != 0:
                # fresh position or flipped through zero
                self.entry = fill_px
                self.hold = 0
            elif abs(pos) > abs(old) and (pos > 0) == (old > 0):
                # added to the position
                if self.entry is None:
                    self.entry = fill_px
                else:
                    self.entry = (self.entry * abs(old) + fill_px * abs(dpos)) / abs(pos)
            # reducing keeps the same entry
            if pos == 0:
                self.entry = None
                self.hold = 0
        self.last_pos = pos
        self.last_cash = cash

    def _split(self, side, typ, qty, price=None):
        out = []
        while qty > 0 and len(out) < self.max_orders:
            q = min(qty, self.max_qty)
            o = {"side": side, "type": typ, "qty": int(q)}
            if typ == "limit":
                o["price"] = self._rt(price)
            out.append(o)
            qty -= q
        return out

    # ---------- main ----------
    def on_tick(self, obs: dict) -> list:
        try:
            return self._run(obs)
        except Exception:
            return []

    def _run(self, obs):
        pos = int(obs.get("position", 0))
        cash = float(obs.get("cash", 0.0))
        bids = obs.get("bids") or []
        asks = obs.get("asks") or []
        bb = obs.get("best_bid")
        ba = obs.get("best_ask")
        mid = obs.get("mid")

        self._update_entry(pos, cash)

        if not (self._ok(bb) and self._ok(ba)) or ba <= bb:
            # One-sided or crossed screen: don't trade blind. Only flatten with limits near the last mid.
            if self._ok(mid):
                self.last_mid = mid
            return []

        if not self._ok(mid):
            mid = 0.5 * (bb + ba)
        self.last_mid = mid
        t = self.tick
        spread_ticks = int(round((ba - bb) / t))

        imb = self._book_imbalance(bids, asks)
        flow = self._tape_flow(obs.get("trade_volumes") or [])
        # Combined read: the stack and the tape together.
        signal = 0.6 * imb + 0.4 * flow

        if self.cooldown > 0:
            self.cooldown -= 1

        orders = []

        # ===== Managing an open position =====
        if pos != 0:
            self.hold += 1
            side = 1 if pos > 0 else -1
            entry = self.entry if self.entry is not None else mid
            # Mark against the price we'd actually get out at.
            exit_px = bb if side > 0 else ba
            pnl_ticks = (exit_px - entry) / t * side
            against = (signal * side) < -self.imb_strong

            # Stop: losers get cut at the market, no hoping.
            if pnl_ticks <= -self.stop_ticks or (against and pnl_ticks < 0) or self.hold > self.max_hold:
                out_side = "sell" if side > 0 else "buy"
                orders += self._split(out_side, "market", abs(pos))
                self.cooldown = 3
                return orders

            # Stack turned against us while green: lock it in.
            if against and pnl_ticks >= 0:
                out_side = "sell" if side > 0 else "buy"
                orders += self._split(out_side, "market", abs(pos))
                self.cooldown = 1
                return orders

            # Otherwise work an exit on the screen.
            if self.hold >= self.scratch_after and (signal * side) < self.imb_strong:
                tgt = entry  # scratch
            else:
                tgt = entry + side * self.target_ticks * t
            if side > 0:
                px = max(self._rt(tgt), ba - t if spread_ticks > 1 else ba)
                px = max(px, bb + t)
                orders += self._split("sell", "limit", abs(pos), px)
            else:
                px = min(self._rt(tgt), bb + t if spread_ticks > 1 else bb)
                px = min(px, ba - t)
                orders += self._split("buy", "limit", abs(pos), px)

            # Pyramid one clip only if the stack is screaming our way and we're already green.
            if (signal * side) > self.imb_hit and pnl_ticks >= 1 and abs(pos) + self.clip <= self.risk_pos \
                    and len(orders) < self.max_orders:
                add_side = "buy" if side > 0 else "sell"
                add_px = bb if side > 0 else ba
                orders += self._split(add_side, "limit", self.clip, add_px)
            return orders[: self.max_orders]

        # ===== Flat: look for the next scalp =====
        if self.cooldown > 0:
            return []

        q = self.clip

        # Stack and tape both heavy one way: get in now, cross if it's really one-sided.
        if signal > self.imb_hit and flow > self.flow_strong and spread_ticks <= 1:
            orders += self._split("buy", "market", q)
            return orders
        if signal < -self.imb_hit and flow < -self.flow_strong and spread_ticks <= 1:
            orders += self._split("sell", "market", q)
            return orders

        # Lean on the heavy side: join it, or step in front of it if there's room.
        if signal > self.imb_strong:
            px = bb + t if spread_ticks >= 2 else bb
            orders += self._split("buy", "limit", q, px)
            return orders
        if signal < -self.imb_strong:
            px = ba - t if spread_ticks >= 2 else ba
            orders += self._split("sell", "limit", q, px)
            return orders

        # Quiet, balanced screen with a wide spread: make the market inside it, both sides.
        if spread_ticks >= 3 and abs(signal) < 0.15:
            half = max(1, q // 2)
            orders += self._split("buy", "limit", half, bb + t)
            orders += self._split("sell", "limit", half, ba - t)
            return orders

        return orders
