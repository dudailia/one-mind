# Strategy: Trades momentum in the direction of where recent trades printed relative to the current mid, using a recency- and volume-weighted trade-location signal to set a target position that is pursued with market orders and skewed passive quotes.
import math
import numpy as np


class Strategy:
    def __init__(self, params: dict):
        self.tick = float(params.get("tick_size", 0.01))
        self.max_pos = int(params.get("max_position", 100))
        self.max_qty = int(params.get("max_order_qty", 10))
        self.max_orders = int(params.get("max_orders_per_tick", 10))
        self.sig_ema = 0.0
        self.alpha = 0.35
        self.gain = 2.2
        self.decay = 0.88
        self.last_pos = None
        self.idle_steps = 0
        self.last_trade_sig = None

    def _trade_location_signal(self, obs):
        prices = obs.get("trade_prices") or []
        vols = obs.get("trade_volumes") or []
        n = min(len(prices), len(vols))
        if n == 0:
            return 0.0
        mid = float(obs.get("mid", 0.0) or 0.0)
        spread = float(obs.get("spread", 0.0) or 0.0)
        if not (mid > 0) or not math.isfinite(mid):
            return 0.0
        half = max(spread * 0.5, self.tick)
        p = np.asarray(prices[-n:], dtype=float)
        v = np.abs(np.asarray(vols[-n:], dtype=float))
        if not np.all(np.isfinite(p)) or not np.all(np.isfinite(v)):
            return 0.0
        # Recency weights: newest trade has weight 1
        w = self.decay ** np.arange(n - 1, -1, -1, dtype=float)
        w = w * (1.0 + np.sqrt(v))
        rel = (p - mid) / half
        rel = np.clip(rel, -4.0, 4.0)
        ws = float(np.sum(w))
        if ws <= 0:
            return 0.0
        return float(np.sum(w * rel) / ws)

    def on_tick(self, obs: dict) -> list:
        orders = []
        pos = int(obs.get("position", 0) or 0)
        best_bid = float(obs.get("best_bid", 0.0) or 0.0)
        best_ask = float(obs.get("best_ask", 0.0) or 0.0)
        mid = float(obs.get("mid", 0.0) or 0.0)

        # Activity tracking
        if self.last_pos is not None and pos == self.last_pos:
            self.idle_steps += 1
        else:
            self.idle_steps = 0
        self.last_pos = pos

        raw = self._trade_location_signal(obs)
        self.sig_ema = (1 - self.alpha) * self.sig_ema + self.alpha * raw
        sig = self.sig_ema

        target = int(round(self.max_pos * math.tanh(self.gain * sig)))
        target = max(-self.max_pos, min(self.max_pos, target))
        diff = target - pos

        n_left = self.max_orders

        # Aggressive move toward target
        if abs(diff) >= 3 and n_left > 0:
            qty = min(self.max_qty, abs(diff))
            orders.append({"side": "buy" if diff > 0 else "sell", "type": "market", "qty": int(qty)})
            n_left -= 1
            traded_aggressively = True
        else:
            traded_aggressively = False

        # Anti-idle: if no position change recently, force a small trade
        if not traded_aggressively and self.idle_steps >= 2 and n_left > 0:
            if diff != 0:
                side = "buy" if diff > 0 else "sell"
            elif sig > 0:
                side = "buy" if pos < self.max_pos else "sell"
            elif sig < 0:
                side = "sell" if pos > -self.max_pos else "buy"
            else:
                side = "sell" if pos > 0 else "buy"
            if side == "buy" and pos >= self.max_pos:
                side = "sell"
            if side == "sell" and pos <= -self.max_pos:
                side = "buy"
            qty = max(1, min(self.max_qty, abs(diff) if diff != 0 else 2))
            orders.append({"side": side, "type": "market", "qty": int(qty)})
            n_left -= 1

        # Passive quotes skewed by the signal
        if best_bid > 0 and best_ask > 0 and best_ask > best_bid and mid > 0 and n_left >= 2:
            room_buy = self.max_pos - pos
            room_sell = self.max_pos + pos
            base = max(1, self.max_qty // 2)
            buy_qty = base + (self.max_qty - base if sig > 0.05 else 0)
            sell_qty = base + (self.max_qty - base if sig < -0.05 else 0)
            buy_qty = int(min(buy_qty, max(0, room_buy)))
            sell_qty = int(min(sell_qty, max(0, room_sell)))

            # Lean: join/improve on the side the signal favors, back off on the other
            if sig > 0.05 and best_ask - best_bid > self.tick * 1.5:
                bid_px = best_bid + self.tick
            else:
                bid_px = best_bid
            if sig < -0.05 and best_ask - best_bid > self.tick * 1.5:
                ask_px = best_ask - self.tick
            else:
                ask_px = best_ask
            if sig > 0.3:
                ask_px = best_ask + self.tick
            if sig < -0.3:
                bid_px = best_bid - self.tick

            bid_px = round(round(bid_px / self.tick) * self.tick, 2)
            ask_px = round(round(ask_px / self.tick) * self.tick, 2)
            if ask_px <= bid_px:
                ask_px = round(bid_px + self.tick, 2)

            if buy_qty > 0 and bid_px > 0:
                orders.append({"side": "buy", "type": "limit", "price": float(bid_px), "qty": buy_qty})
            if sell_qty > 0 and ask_px > 0:
                orders.append({"side": "sell", "type": "limit", "price": float(ask_px), "qty": sell_qty})

        return orders[: self.max_orders]
