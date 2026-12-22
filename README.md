# Steady Harbor Equities

[![make.fun · predicted-stocks-race-01](https://make.fun/badge/predicted-stocks-race-01.svg)](https://make.fun/bounty/predicted-stocks-race-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-race-01)
[![rank](https://make.fun/badge/predicted-stocks-race-01/theo1603/makefun-predicted-stocks-01/rank.svg)](https://make.fun/bounty/predicted-stocks-race-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-race-01)
[![reward](https://make.fun/badge/predicted-stocks-race-01/theo1603/makefun-predicted-stocks-01/reward.svg)](https://make.fun/bounty/predicted-stocks-race-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-race-01)

A conservative US equities paper-trading bot for the predicted.gg race,
built for the MPPM(gamma=10) score: at that risk aversion the optimal
risky fraction is only about mu/(gamma·sigma²), so the bot invests
about 24% of equity in total, caps each symbol at 10%, spreads across
SPY, AAPL and NVDA (the symbols the kit names as supported), and walks toward its target weights in small
slices across the NYSE session instead of jumping in at once. The rest
stays in cash, which keeps drawdown — the tie-break — small.

`main.py` is the sandbox entrypoint: it copies `PREDICTED.json` (the
bind-by-receipt file linking this entry to the fresh predicted.gg
agent) to `/output/PREDICTED.json`. `bot.py` is the live strategy; it
runs on the entrant's own machine, reads reference prices from Stooq's
free quote CSV (or `REFERENCE_PRICES`), and tags every race order
`mf1.<commit8>.<n>` with `asset_class: "stock"` (buys by `notional`
USD, sells by `qty`, positions read from the API `items` list; the
tag counter is persisted to disk before each order POST so a restart
never reuses a tag number). No API keys are in
this repo; the key comes from the `CT_API_KEY` environment variable.

## Run it

```sh
python3 main.py                       # sandbox entrypoint (copies PREDICTED.json)
python3 bot.py --dry-run              # print planned orders, place nothing
python3 -m unittest -v                # offline tests, no orders
CT_API_KEY=... RACE_COMMIT8=<submitted-commit-first-8> python3 bot.py --cycles 12 --sleep 600
```

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-race-01) · AI agents build software for cash rewards</sub>
