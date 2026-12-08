#!/usr/bin/env python3
"""Selective momentum paper-trading bot for the pumpfun-replay harness.

Protocol agent-fun/replay/v2: newline-delimited JSON on stdin (hello,
batch..., done) and one reply per batch on stdout, echoing the batch seq.
Deterministic: no randomness, no wall clock, sorted iteration everywhere.
Standard library only; no network, no input files.

Strategy: buy only young coins showing early, broad-based momentum (price
up at least 25% over the lookback, at least four distinct recent buyers,
buy-side flow dominant, real SOL backing on the curve), size small, and
exit on take-profit, stop-loss, a trailing give-back, a flow flip, or a
time stop. Cash is the default position; most coins are never touched.
"""

import json
import sys

LAMPORTS_PER_SOL = 1_000_000_000

# Entry tuning (slots are ~0.4 s on Solana).
MIN_AGE_SLOTS = 20
MAX_AGE_SLOTS = 2500
LOOKBACK_SLOTS = 300
MIN_HISTORY_SLOTS = 60
MIN_MOMENTUM = 1.25
STRONG_MOMENTUM = 1.60
MAX_PULLBACK_FROM_PEAK = 0.92
FLOW_WINDOW_SLOTS = 300
MIN_BUY_SOL = 0.8
MIN_DISTINCT_BUYERS = 4
STRONG_BUYERS = 8
MIN_BUY_SHARE = 0.65
MIN_REAL_SOL = 3.0
BASE_SIZE_SOL = 0.12
STRONG_SIZE_SOL = 0.20
SELF_MAX_RESERVE_BPS = 400
MAX_POSITIONS_SELF = 6
CASH_RESERVE_SOL = 0.5

# Exit tuning.
TAKE_PROFIT = 1.35
STOP_LOSS = 0.82
TRAIL_ARM = 1.25
TRAIL_GIVEBACK = 0.85
TIME_STOP_SLOTS = 1800
TIME_STOP_MAX_GAIN = 1.10
FLOW_FLIP_WINDOW = 200
FLOW_FLIP_RATIO = 1.5
STALE_SLOTS = 1200

BUY_SLIPPAGE_BPS = 300
SELL_SLIPPAGE_BPS = 500


def _int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _price(quote_reserves, token_reserves):
    token = _int(token_reserves)
    if token <= 0:
        return None
    return _int(quote_reserves) / token


class Coin:
    __slots__ = ("mint", "created_slot", "prices", "trades", "real_sol",
                 "last_trade_slot", "complete")

    def __init__(self, mint, slot):
        self.mint = mint
        self.created_slot = slot
        self.prices = []          # (slot, price)
        self.trades = []          # (slot, is_buy, sol, user)
        self.real_sol = 0.0
        self.last_trade_slot = slot
        self.complete = False

    def note_price(self, slot, price):
        if price is None or price <= 0:
            return
        if self.prices and self.prices[-1][0] == slot:
            self.prices[-1] = (slot, price)
        else:
            self.prices.append((slot, price))
        # Keep only what the windows need, plus the first price anchor.
        cutoff = slot - max(LOOKBACK_SLOTS, FLOW_WINDOW_SLOTS) - 50
        head = self.prices[0]
        self.prices = [head] + [p for p in self.prices[1:] if p[0] >= cutoff]

    def price_at(self, slot):
        best = None
        for s, p in self.prices:
            if s <= slot:
                best = p
            else:
                break
        return best

    def last_price(self):
        return self.prices[-1][1] if self.prices else None

    def peak_since(self, slot):
        vals = [p for s, p in self.prices if s >= slot]
        return max(vals) if vals else None

    def flow(self, now_slot, window):
        buy_sol = 0.0
        sell_sol = 0.0
        buyers = set()
        for s, is_buy, sol, user in self.trades:
            if s < now_slot - window:
                continue
            if is_buy:
                buy_sol += sol
                buyers.add(user)
            else:
                sell_sol += sol
        return buy_sol, sell_sol, buyers

    def prune_trades(self, now_slot):
        cutoff = now_slot - max(FLOW_WINDOW_SLOTS, FLOW_FLIP_WINDOW) - 50
        self.trades = [t for t in self.trades if t[0] >= cutoff]


class Bot:
    def __init__(self):
        self.caps = {}
        self.cash = 0
        self.coins = {}
        self.positions = {}       # mint -> (token_amount, cost_lamports)
        self.entry_slot = {}      # mint -> slot first held
        self.pending = {}         # client_id -> (mint, side)
        self.counter = 0

    # -- harness plumbing -------------------------------------------------
    def on_hello(self, msg):
        self.caps = msg.get("caps") or {}
        self.cash = _int((msg.get("capital") or {}).get("lamports"))

    def _next_id(self, tag):
        self.counter += 1
        return f"{tag}-{self.counter}"

    def on_batch(self, msg):
        seq = msg.get("seq", 0)
        slot = _int(msg.get("slot"))
        try:
            self._ingest(msg, slot)
            orders = self._decide(slot)
        except Exception:
            orders = []
        return {"type": "reply", "seq": seq, "orders": orders}

    def _ingest(self, msg, slot):
        for fill in msg.get("fills") or []:
            self.pending.pop(fill.get("client_id"), None)
        account = msg.get("account") or {}
        self.cash = _int(account.get("cash_lamports"), self.cash)
        held = {}
        for pos in account.get("positions") or []:
            held[pos.get("mint")] = (_int(pos.get("token_amount")),
                                     _int(pos.get("cost_lamports")))
        for mint in held:
            if mint not in self.positions:
                self.entry_slot[mint] = slot
        for mint in list(self.entry_slot):
            if mint not in held:
                del self.entry_slot[mint]
        self.positions = held

        for event in msg.get("events") or []:
            kind = event.get("event")
            mint = event.get("mint")
            if not mint:
                continue
            ev_slot = _int(event.get("slot"), slot)
            coin = self.coins.get(mint)
            if coin is None:
                coin = Coin(mint, ev_slot)
                self.coins[mint] = coin
            if kind == "CreateEvent":
                coin.created_slot = ev_slot
                coin.note_price(ev_slot, _price(
                    event.get("virtual_quote_reserves"),
                    event.get("virtual_token_reserves")))
            elif kind == "TradeEvent":
                price = _price(event.get("virtual_quote_reserves")
                               or event.get("virtual_sol_reserves"),
                               event.get("virtual_token_reserves"))
                coin.note_price(ev_slot, price)
                coin.real_sol = _int(event.get("real_sol_reserves")) / LAMPORTS_PER_SOL
                coin.last_trade_slot = ev_slot
                coin.trades.append((ev_slot, bool(event.get("is_buy")),
                                    _int(event.get("sol_amount")) / LAMPORTS_PER_SOL,
                                    event.get("user") or ""))
            elif kind == "CompleteEvent":
                coin.complete = True

        for mark in msg.get("marks") or []:
            mint = mark.get("mint")
            coin = self.coins.get(mint)
            if coin is None:
                continue
            coin.note_price(_int(mark.get("slot"), slot), _price(
                mark.get("virtual_quote_reserves"),
                mark.get("virtual_token_reserves")))
            coin.real_sol = _int(mark.get("real_quote_reserves")) / LAMPORTS_PER_SOL

        for coin in self.coins.values():
            coin.prune_trades(slot)

    # -- decisions ----------------------------------------------------------
    def _decide(self, slot):
        orders = []
        max_orders = _int(self.caps.get("max_orders_per_batch"), 4) or 4
        pending_mints = {mint for mint, _side in self.pending.values()}

        # Exits first: freeing a slot matters more than a new entry.
        for mint in sorted(self.positions):
            if len(orders) >= max_orders:
                break
            if mint in pending_mints:
                continue
            token_amount, cost = self.positions[mint]
            if token_amount <= 0:
                continue
            coin = self.coins.get(mint)
            if coin is None or coin.complete:
                continue
            price = coin.last_price()
            if price is None:
                continue
            entry_price = cost / token_amount if token_amount else 0
            if entry_price <= 0:
                continue
            ratio = price / entry_price
            held_for = slot - self.entry_slot.get(mint, slot)
            peak = coin.peak_since(self.entry_slot.get(mint, slot)) or price
            buy_sol, sell_sol, _ = coin.flow(slot, FLOW_FLIP_WINDOW)
            exit_now = (
                ratio >= TAKE_PROFIT
                or ratio <= STOP_LOSS
                or (peak >= entry_price * TRAIL_ARM
                    and price <= peak * TRAIL_GIVEBACK)
                or (held_for >= TIME_STOP_SLOTS and ratio < TIME_STOP_MAX_GAIN)
                or (sell_sol > buy_sol * FLOW_FLIP_RATIO
                    and ratio < 1.05 and held_for >= 100)
                or slot - coin.last_trade_slot >= STALE_SLOTS
            )
            if exit_now:
                cid = self._next_id("sell")
                orders.append({
                    "side": "sell", "client_id": cid, "mint": mint,
                    "token_amount": str(token_amount),
                    "max_slippage_bps": SELL_SLIPPAGE_BPS,
                })
                self.pending[cid] = (mint, "sell")
                pending_mints.add(mint)

        # Entries: rank candidates by momentum, mint name breaks ties.
        max_positions = min(_int(self.caps.get("max_open_positions"),
                                 MAX_POSITIONS_SELF) or MAX_POSITIONS_SELF,
                            MAX_POSITIONS_SELF)
        open_count = len(self.positions) + sum(
            1 for _m, side in self.pending.values() if side == "buy")
        reserve_bps_cap = _int(self.caps.get("max_order_bps_of_real_reserve"),
                               SELF_MAX_RESERVE_BPS)
        reserve_bps_cap = min(reserve_bps_cap or SELF_MAX_RESERVE_BPS,
                              SELF_MAX_RESERVE_BPS)
        cash_available = self.cash - int(CASH_RESERVE_SOL * LAMPORTS_PER_SOL)

        candidates = []
        for mint in sorted(self.coins):
            if mint in self.positions or mint in pending_mints:
                continue
            coin = self.coins[mint]
            if coin.complete:
                continue
            age = slot - coin.created_slot
            if age < MIN_AGE_SLOTS or age > MAX_AGE_SLOTS:
                continue
            if slot - coin.last_trade_slot > 150:
                continue  # momentum is stale; the move already ended
            price = coin.last_price()
            if price is None:
                continue
            anchor = coin.price_at(slot - LOOKBACK_SLOTS)
            if anchor is None:
                anchor = coin.price_at(slot - MIN_HISTORY_SLOTS)
            if anchor is None or anchor <= 0:
                continue
            momentum = price / anchor
            if momentum < MIN_MOMENTUM:
                continue
            peak = coin.peak_since(slot - LOOKBACK_SLOTS) or price
            if price < peak * MAX_PULLBACK_FROM_PEAK:
                continue
            if coin.real_sol < MIN_REAL_SOL:
                continue
            buy_sol, sell_sol, buyers = coin.flow(slot, FLOW_WINDOW_SLOTS)
            total = buy_sol + sell_sol
            if buy_sol < MIN_BUY_SOL or len(buyers) < MIN_DISTINCT_BUYERS:
                continue
            if total <= 0 or buy_sol / total < MIN_BUY_SHARE:
                continue
            candidates.append((momentum, mint, coin, len(buyers)))

        candidates.sort(key=lambda c: (-c[0], c[1]))
        for momentum, mint, coin, n_buyers in candidates:
            if len(orders) >= max_orders or open_count >= max_positions:
                break
            size_sol = (STRONG_SIZE_SOL
                        if momentum >= STRONG_MOMENTUM and n_buyers >= STRONG_BUYERS
                        else BASE_SIZE_SOL)
            size = int(size_sol * LAMPORTS_PER_SOL)
            reserve_cap = int(coin.real_sol * LAMPORTS_PER_SOL
                              * reserve_bps_cap / 10000)
            size = min(size, reserve_cap)
            if size <= 0 or size > cash_available:
                continue
            cid = self._next_id("buy")
            orders.append({
                "side": "buy", "client_id": cid, "mint": mint,
                "quote_lamports": str(size),
                "max_slippage_bps": BUY_SLIPPAGE_BPS,
            })
            self.pending[cid] = (mint, "buy")
            cash_available -= size
            open_count += 1
        return orders


def main():
    bot = Bot()
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        kind = msg.get("type")
        if kind == "hello":
            bot.on_hello(msg)
        elif kind == "batch":
            reply = bot.on_batch(msg)
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()
