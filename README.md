# Northstar Momentum — truncated-return basket for MPPM gamma=10

[![make.fun](https://make.fun/badge/predicted-crypto-race-02.svg)](https://make.fun/bounty/predicted-crypto-race-02)
[![rank](https://make.fun/badge/predicted-crypto-race-02/0xwhalex/northstar-momentum/rank.svg)](https://make.fun/bounty/predicted-crypto-race-02)
[![reward](https://make.fun/badge/predicted-crypto-race-02/0xwhalex/northstar-momentum/reward.svg)](https://make.fun/bounty/predicted-crypto-race-02)

Entry for make.fun `predicted-crypto-race-02`: a live paper-trading bot on
predicted.gg, bound by receipt in `PREDICTED.json`.

## Strategy

The race ranks by annualized MPPM at gamma=10 over two UTC day splits, and a
paid place only needs to beat cash par (MPPM > 0). Gamma=10 penalizes
variance roughly five times harder than it rewards mean return, so the bot
truncates its own return distribution instead of chasing a big day:

- One diversified long basket (BTC/ETH/SOL, 60% of the $100k paper equity),
  entered in six tranches — entry plus exit alone clears the 10-fill gate.
- Flatten everything at +$180 equity, at -$350, or 45 minutes before the
  deadline, whichever comes first.
- Then stay flat. A locked small positive split beats a busy book that
  gives it back in one bad hour.

Crypto taker fees on the venue are 10 bps, so the basket pays about $120
round trip; take-profit needs about a +0.5% basket move.

## Layout

- `main.py` — sandbox entrypoint; copies `PREDICTED.json` to `/output`.
- `bot.py` — the live bot (runs on the entrant's machine, paper only,
  `CT_API_KEY` from the environment, never committed).
- `PREDICTED.json` — bind-by-receipt for the fresh predicted.gg agent.
