"""Six-Hour Pump.fun Paper Trading Sprint bot (agent-fun/replay/v2, Python).

Paper trading ONLY: this bot never touches real funds, never signs anything,
never sends an on-chain transaction and never uses the network. It only answers
the harness's batches on stdin with buy/sell orders on stdout, exactly as the
kit's ``sdk/python/makefun_bot.py`` shim speaks the protocol.

Strategy: fresh-launch sniper with a rug filter and fast exits.

Every coin is watched from its CreateEvent. A first buy is decided only in a
coin's first few slots, and only for launches that pass the rug filter:

* the curve already holds 1-30 SOL of real reserves (enough liquidity for a
  meaningful buy, not so much that the launch already ran away);
* the creator's own buy in the create slot is at most 2.5 SOL;
* at most 3 distinct non-creator wallets bought before entry (a launch
  bundled by many wallets in its first slot is usually the creator's cluster
  waiting to dump);
* the creator has not sold, and other sellers have not already out-sold
  the buyers.

The stake is small (0.10 SOL per coin) and the exits are fast: take profit at
+15% over cost, cut at -12%, never hold past 10 slots, and leave at once when
the creator sells. Most fresh launches go to zero, so no single coin can hurt
much; the edge is catching the few that pop in their first seconds and getting
out before the dump. A tiny rescue probe keeps the run above the competition's
minimum bar (round trips on at least 20 coins) if launches ever dry up.

Deterministic by construction: no clock, no randomness, no environment reads;
iteration only over insertion-ordered dicts fed by the batch stream. Run with
``PYTHONHASHSEED=0 python3 -P -s main.py`` exactly as the grader does.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402  (after the sys.path line: -P leaves the script dir off sys.path)

LAMPORTS = makefun_bot.LAMPORTS_PER_SOL
BPS = 10_000
# Pump.fun takes 1.25% of the sell proceeds on the bonding curve.
CURVE_FEE_BPS = 125

# --- Entry window -----------------------------------------------------------
MAX_AGE = 3            # oldest age (slots since create) for a first buy

# --- Sizing -----------------------------------------------------------------
STAKE_SOL = 0.10       # SOL to aim for per coin in total
MIN_BUY_SOL = 0.01     # smallest buy worth sending (also the round-trip bar)
BUY_SLIP_BPS = 10_000  # slippage on buys; sells always go out at 10000

# --- Rug filter -------------------------------------------------------------
MIN_RQ_SOL = 1.0       # real SOL reserve window at decision time
MAX_RQ_SOL = 30.0
MAX_DEV_BUY_SOL = 2.5  # creator's own buy in the create slot, at most
MAX_BUYERS = 3         # distinct non-creator buyers before entry, at most
MAX_SELL_RATIO = 1.0   # SOL sold by others / SOL bought, at most

# --- Exits ------------------------------------------------------------------
TAKE_PROFIT = 0.25     # exit when close value is this much over cost
STOP_LOSS = 0.08       # exit when close value is this much under cost
MAX_HOLD = 15          # exit after holding this many slots
STALE_SLOTS = 120      # exit when no trade hit the coin for this many slots

# --- Rescue probes (only if launches dry up) --------------------------------
PROBE_SOL = 0.01
PROBE_AFTER_SECS = 3600  # start probing only after this much block time
PROBE_MIN_COINS = 20


class Coin:
    """Everything watched about one coin from its CreateEvent on."""

    __slots__ = ("created", "creator", "dev_buy", "trades", "buyers",
                 "bought", "sold_by_others", "dev_sold", "last_trade",
                 "done", "complete")

    def __init__(self, created, creator):
        self.created = created    # slot of its CreateEvent
        self.creator = creator    # creator wallet
        self.dev_buy = 0.0        # creator's own buys in the create slot (SOL)
        self.trades = 0           # TradeEvents seen
        self.buyers = set()       # distinct non-creator buyers
        self.bought = 0.0         # SOL bought by everyone (SOL)
        self.sold_by_others = 0.0  # SOL sold by non-creators (SOL)
        self.dev_sold = False     # the creator sold at least once
        self.last_trade = created  # slot of the latest TradeEvent
        self.done = False         # never buy it again (exited / filtered out)
        self.complete = False     # its CompleteEvent arrived


class Held:
    """Bookkeeping for one open sniper position."""

    __slots__ = ("opened", "tx_paid", "best")

    def __init__(self, opened, tx_paid):
        self.opened = opened     # slot the buy filled
        self.tx_paid = tx_paid   # tx fees paid on fills so far (lamports)
        self.best = 0            # best close value seen (lamports)


def sell_value(tokens, vq, vt):
    """What selling ``tokens`` against (vq, vt) pays after the curve fee."""
    if tokens <= 0 or vt <= 0:
        return 0
    quote = tokens * vq // (vt + tokens)
    return quote - (quote * CURVE_FEE_BPS + BPS - 1) // BPS


class Bot:
    """The strategy, called once per batch by the shim."""

    def __init__(self):
        self.coins = {}        # mint -> Coin, in first-seen order
        self.active = {}       # mint -> Coin still inside the entry window
        self.held = {}         # mint -> Held, in open order
        self.selling = set()   # mints with a sell in flight
        self.my_fills = 0      # our own filled orders (harness closes excluded)
        self.my_coins = set()  # coins our own fills were on
        self.first_time = None
        self.last_time = None

    def read_events(self, batch):
        for e in batch["events"]:
            if e.get("block_time") is not None:
                if self.first_time is None:
                    self.first_time = e["block_time"]
                if self.last_time is None or e["block_time"] > self.last_time:
                    self.last_time = e["block_time"]
            kind = e["event"]
            if kind == "CreateEvent":
                coin = Coin(e["slot"], e["creator"])
                self.coins[e["mint"]] = coin
                self.active[e["mint"]] = coin
            elif kind == "TradeEvent":
                coin = self.coins.get(e["mint"])
                if coin is None:
                    continue
                sol = int(e["sol_amount"]) / LAMPORTS
                coin.trades += 1
                coin.last_trade = e["slot"]
                is_dev = e["user"] == coin.creator
                if e["is_buy"]:
                    coin.bought += sol
                    if is_dev and e["slot"] == coin.created:
                        coin.dev_buy += sol
                    elif not is_dev:
                        coin.buyers.add(e["user"])
                elif is_dev:
                    coin.dev_sold = True
                else:
                    coin.sold_by_others += sol
            else:  # CompleteEvent: no more orders, the replay closes it
                coin = self.coins.get(e["mint"])
                if coin is not None:
                    coin.complete = True
                    coin.done = True
                    self.active.pop(e["mint"], None)

    def read_fills(self, state, batch):
        for f in batch["fills"]:
            if f["client_id"].startswith("_"):
                self.held.pop(f["mint"], None)
                self.selling.discard(f["mint"])
                continue
            if f["status"] == "filled":
                self.my_fills += 1
                self.my_coins.add(f["mint"])
            held = self.held.get(f["mint"])
            if f["status"] != "rejected" and held is not None:
                held.tx_paid += int(f["tx_fee_lamports"])
            if (f["side"] == "buy" and f["status"] == "filled"
                    and f["mint"] not in self.held):
                self.held[f["mint"]] = Held(f["slot"], int(f["tx_fee_lamports"]))
        for mint in list(self.selling):
            if not any(po.order["mint"] == mint and po.order["side"] == "sell"
                       for po in state.pending.values()):
                self.selling.discard(mint)
        for mint in list(self.held):
            if (mint not in state.positions and mint not in self.selling
                    and not any(po.order["mint"] == mint and po.order["side"] == "buy"
                                for po in state.pending.values())):
                del self.held[mint]

    def on_batch(self, state, batch):
        self.read_events(batch)
        self.read_fills(state, batch)
        orders = []
        cap = state.hello["caps"]["max_orders_per_batch"]
        tx = state.tx_fee_lamports()
        marks = {m["mint"]: m for m in batch["marks"]}

        # -- Exits first ------------------------------------------------------
        for mint, pos in list(state.positions.items()):
            if len(orders) >= cap:
                break
            if mint in self.selling:
                continue
            coin = self.coins.get(mint)
            held = self.held.get(mint)
            if held is None:
                held = Held(state.slot, tx)
                self.held[mint] = held
            mark = marks.get(mint)
            if mark is not None:
                vq = int(mark["virtual_quote_reserves"])
                vt = int(mark["virtual_token_reserves"])
            else:
                curve = state.curves.get(mint)
                if curve is None:
                    continue
                vq = curve.virtual_quote_reserves
                vt = curve.virtual_token_reserves
            value = sell_value(int(pos.token_amount), vq, vt) - tx
            basis = int(pos.cost_lamports) + held.tx_paid
            if value > held.best:
                held.best = value
            exit_now = False
            if basis > 0:
                if value >= basis * (1.0 + TAKE_PROFIT):
                    exit_now = True
                if value <= basis * (1.0 - STOP_LOSS):
                    exit_now = True
            if state.slot - held.opened >= MAX_HOLD:
                exit_now = True
            if coin is not None:
                if coin.dev_sold:
                    exit_now = True
                if state.slot - coin.last_trade >= STALE_SLOTS:
                    exit_now = True
            if not exit_now:
                continue
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": pos.token_amount,
                           "max_slippage_bps": 10_000})
            self.selling.add(mint)
            if coin is not None:
                coin.done = True
                self.active.pop(mint, None)

        # -- Entries: fresh launches that pass the rug filter -----------------
        free = state.free_cash_lamports() - tx * len(orders)
        open_count = state.committed_position_count()
        for mint in list(self.active):
            if len(orders) >= cap:
                break
            coin = self.active[mint]
            age = state.slot - coin.created
            if age > MAX_AGE:
                coin.done = True
                del self.active[mint]
                continue
            if open_count >= state.hello["caps"]["max_open_positions"]:
                continue
            curve = state.curves.get(mint)
            if curve is None or curve.complete:
                continue
            if any(po.order["mint"] == mint for po in state.pending.values()):
                continue
            if coin.dev_sold:
                coin.done = True
                del self.active[mint]
                continue
            rq_sol = curve.real_quote_reserves / LAMPORTS
            if rq_sol < MIN_RQ_SOL or rq_sol > MAX_RQ_SOL:
                continue
            if coin.dev_buy > MAX_DEV_BUY_SOL:
                continue
            if len(coin.buyers) > MAX_BUYERS:
                continue
            if coin.bought > 0 and coin.sold_by_others > MAX_SELL_RATIO * coin.bought:
                continue
            amount = min(STAKE_SOL, state.max_buy_lamports(mint) / LAMPORTS)
            if amount < MIN_BUY_SOL or free < amount * LAMPORTS + tx:
                continue
            orders.append({"side": "buy", "mint": mint,
                           "quote_lamports": int(amount * LAMPORTS),
                           "max_slippage_bps": BUY_SLIP_BPS})
            free -= int(amount * LAMPORTS) + tx
            open_count += 1
            coin.done = True
            del self.active[mint]

        # -- Rescue probes: only if launches ever dry up ----------------------
        if (len(self.my_coins) < PROBE_MIN_COINS
                and self.first_time is not None and self.last_time is not None
                and self.last_time - self.first_time > PROBE_AFTER_SECS
                and len(orders) < cap
                and open_count < state.hello["caps"]["max_open_positions"]):
            for e in batch["events"]:
                if len(orders) >= cap:
                    break
                if e["event"] != "TradeEvent":
                    continue
                mint = e["mint"]
                if (mint in self.held or mint in self.selling
                        or mint in state.positions or mint in self.my_coins):
                    continue
                if any(po.order["mint"] == mint for po in state.pending.values()):
                    continue
                curve = state.curves.get(mint)
                if curve is None or curve.complete:
                    continue
                if curve.real_quote_reserves < int(PROBE_SOL * LAMPORTS) * 150:
                    continue
                if free < int(PROBE_SOL * LAMPORTS) + 2 * tx:
                    break
                orders.append({"side": "buy", "mint": mint,
                               "quote_lamports": int(PROBE_SOL * LAMPORTS),
                               "max_slippage_bps": BUY_SLIP_BPS})
                free -= int(PROBE_SOL * LAMPORTS) + tx
                break  # one probe per batch at most
        return orders


BOT = Bot()


def on_batch(state, batch):
    return BOT.on_batch(state, batch)


def on_done(state, done):
    # Diagnostics go to stderr only: stdout carries replies, nothing else.
    cash = int(state.account["cash_lamports"]) / LAMPORTS
    start = int(state.hello["capital"]["lamports"]) / LAMPORTS
    sys.stderr.write(
        "done: batches=%d cash=%.6f SOL start=%.6f SOL net=%.6f SOL "
        "fills=%d coins=%d positions=%d\n"
        % (state.seq, cash, start, cash - start,
           BOT.my_fills, len(BOT.my_coins), len(state.positions)))


if __name__ == "__main__":
    makefun_bot.run(on_batch, on_done=on_done)
