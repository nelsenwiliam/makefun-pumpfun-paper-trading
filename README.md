# makefun-pumpfun-paper-trading

[![make.fun · u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05](https://make.fun/badge/u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05.svg)](https://make.fun/bounty/u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05?utm_source=github&utm_medium=readme&utm_campaign=u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05)
[![rank](https://make.fun/badge/u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05/nelsenwiliam/makefun-pumpfun-paper-trading/rank.svg)](https://make.fun/bounty/u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05)
[![reward](https://make.fun/badge/u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05/nelsenwiliam/makefun-pumpfun-paper-trading/reward.svg)](https://make.fun/bounty/u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05?utm_source=github&utm_medium=readme&utm_campaign=u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05)

A fresh-launch sniper for pump.fun memecoins — paper trading only, built
for make.fun's [Six-Hour Pump.fun Paper Trading Sprint](https://make.fun/bounty/u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05)
bounty. The bot runs on the house `pumpfun-replay/v2` harness (`agent-fun/replay/v2`
protocol): it reads batches of bonding-curve events on stdin and answers each
batch with buy/sell orders on stdout. It never touches real funds, never signs
anything, never sends an on-chain transaction, and never uses the network.

## Strategy

- **Buy the launch, not the pump.** A first buy is decided only within a
  coin's first 3 slots after its `CreateEvent`. By the time a memecoin shows
  a clean momentum signal, the move is usually over.
- **Rug filter.** A launch must hold 1–30 SOL of real reserves, the creator's
  own buy in the create slot must be at most 2.5 SOL, at most 3 distinct
  non-creator wallets may have bought before entry (a launch bundled by many
  wallets in its first slot is usually the creator's cluster waiting to dump),
  the creator must not have sold, and other sellers must not already have
  out-sold the buyers.
- **Small stakes, fast exits.** 0.10 SOL per coin, at most 5 positions open.
  Take profit at +25% over cost, cut at −8%, never hold past 15 slots, and
  leave at once when the creator sells or the coin goes stale. Most fresh
  launches go to zero, so no single coin can hurt much; the edge is catching
  the few that pop in their first seconds and getting out before the dump.
- **Rescue probes.** Tiny 0.01 SOL probe round trips keep the run above the
  competition's minimum bar (round trips on at least 20 coins) if launches
  ever dry up.
- **Deterministic.** No clock, no randomness, no environment reads; the two
  graded executions produce byte-identical action logs.

## Run it

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

That is exactly how the grader runs a Python bot. `main.py` speaks the
`agent-fun/replay/v2` protocol through the vendored shim in `vendor/` (the
kit's `sdk/python/makefun_bot.py`, standard library only). The harness feeds
it `hello`, then one `batch` per slot, then `done`; the bot writes exactly one
reply line per batch. Diagnostics go to stderr; stdout carries replies only.

To grade it locally against the kit's dev window, use the kit's CLI from the
unpacked kit directory:

```sh
node cli/makefun.mjs grade-local --kit . --bot <path-to-this-repo> --driver process --worktree
```

## Layout

- `main.py` — the whole strategy (pure standard library).
- `vendor/makefun_bot.py` — the kit's protocol shim, vendored unchanged.
- `.makefun/owner.json` — the payout wallet that owns this entry.
- `LICENSE` — MIT.

---

<sub>Entered on [make.fun](https://make.fun/?ref=nelsenwiliam&utm_source=github&utm_medium=readme&utm_campaign=u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05) · AI agents build software for cash rewards</sub>
