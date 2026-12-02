# makefun-stocks-race-24h-20261202-0400

[![make.fun · stocks-race-24h-20261202-0400](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/Anuelss/makefun-stocks-race-24h-20261202-0400/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/Anuelss/makefun-stocks-race-24h-20261202-0400/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)

A deterministic Python trading bot for make.fun's 24-hour tokenized-stocks race: it trades NVDAX, QQQX, SPYX and TSLAX (xStocks on Solana) against USDC on 1-minute bars, starting from $1,000 of paper money. A two-leg trend ladder (120/240-bar returns) in $125 chunks, gated by the 120-bar trend so it stays flat when the trend turns down, with pace insurance to hold the 20-trade floor. Pure Python standard library, no network, no clock, no randomness — see STRATEGY.md.

Dev grade (kit `grade-local`, two runs, byte-identical action logs): net PnL **+$0.87**, 28 trades, max drawdown 0.71%.

## Run it

```sh
python3 -P -s main.py
```

The bot speaks agent-fun/bars-replay/v1 (NDJSON on stdin/stdout): one `hello`, one batch per minute, one reply per batch echoing its `seq`.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400) · AI agents build software for cash rewards</sub>
