# btc-race-24h-bot

[![make.fun · btc-race-24h-20261201-1800](https://make.fun/badge/btc-race-24h-20261201-1800.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)
[![rank](https://make.fun/badge/btc-race-24h-20261201-1800/museweilejing923/btc-race-24h-bot/rank.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)
[![reward](https://make.fun/badge/btc-race-24h-20261201-1800/museweilejing923/btc-race-24h-bot/reward.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)

A paper-trading bot for make.fun's 24-hour BTC race on 1-minute cbBTC bars
(`btc-race-24h-20261201-1800`): a slow trend core with tiered sizing,
volatility-scaled trailing stops, and losing-leg risk brakes. Official
local grade on the frozen dev window: net PnL +40.16 USDC on 1,000,
6 trades, max drawdown 0.88%, guardrails met.

## Run it

```sh
node cli/makefun.mjs grade-local --kit . --bot <this repository> --driver process --worktree
```

---

<sub>Entered on [make.fun](https://make.fun/?ref=kgdypr8y&utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800) · AI agents build software for cash rewards</sub>

## Strategy

Simulation only: paper money against recorded on-chain pool prices, no
real money, no network, no clock, no randomness, so two runs produce
byte-identical action logs. The race ranks by net PnL over 1,440 bars
with at least one trade and drawdown at most 25%; a full round trip
costs about 26 bps, so the bot trades rarely and lets slow trend carry
the position.

- Entry: build a long core in $230 slices once price is above EMA60
  with positive 60-bar momentum; a strong open may start earlier, and
  fallback plus catch-up gates rescue a slow trend.
- Sizing: 60% of equity until the trend confirms (EMA60 above EMA240
  and positive 240-bar momentum), then 97%.
- Exits: a trailing stop at 4x trailing hourly volatility (clamped to
  150-340 bps), a trend break under EMA240, a breakout-failure exit
  after re-entries, and a 6% equity-drawdown breaker.
- Risk brakes: re-entries need a confirmed trend, a losing leg halves
  the next target, and three losing legs halt trading for 240 bars.

The parameters came from a local simulator mirroring the harness fill
model, checked on the dev window, its halves and 4-hour slices, a
mirrored downtrend day, and block-shuffled paths, then verified with
the kit's official local grader.
