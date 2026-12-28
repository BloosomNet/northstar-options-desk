# northstar-options-desk

[![make.fun · predicted-options-all-week-01](https://make.fun/badge/predicted-options-all-week-01.svg)](https://make.fun/bounty/predicted-options-all-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-options-all-week-01)
[![rank](https://make.fun/badge/predicted-options-all-week-01/BloosomNet/northstar-options-desk/rank.svg)](https://make.fun/bounty/predicted-options-all-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-options-all-week-01)
[![reward](https://make.fun/badge/predicted-options-all-week-01/BloosomNet/northstar-options-desk/reward.svg)](https://make.fun/bounty/predicted-options-all-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-options-all-week-01)

Northstar Options Desk is a conservative live options paper-trading bot for
predicted.gg, built for the make.fun "Race a live US stocks and crypto
options bot on predicted.gg for a week" bounty. It trades only
asset_class `option` contracts: the liquid Deribit BTC_USDC and ETH_USDC
chains listed on predicted.gg.

## Strategy

Defined-risk credit spreads only. Each set is a small iron condor per
underlying: a put credit spread with the short strike near 90% of spot and
a call credit spread with the short strike near 112% of spot, on the
nearest expiry 7-45 days out. The protective long leg is always bought
before the short leg is sold, so the desk is never naked short. Size
targets at most about $90 of max loss per spread against $100,000 of paper
equity, keeping variance tiny for the MPPM(gamma=10) score while collecting
theta in a high implied-volatility market.

Risk guards: a hard stop closes everything and halts below $97,000 equity;
a spread is closed if spot breaches its short strike or its mark falls to
40% of the credit collected; no new spreads after 2027-01-03; at most two
sets are opened during the race, so there is no churn. Every race order is
tagged `mf1.<commit8>.<n>` with a crash-safe counter recovered from the
venue order list and the local state file.

Market data comes from Deribit's public API; every symbol is verified
tradable on predicted.gg before an order is placed. `PREDICTED.json` at the
repository root is the signed bind-by-receipt file linking this entry to
the fresh predicted.gg agent, and the root `main.py` entrypoint copies it
to the grader output directory byte for byte.

## Run it

```sh
python3 -m unittest discover -s tests -v
RACE_COMMIT8=<commit8> python3 python/main.py          # dry-run plan
LIVE=1 CT_API_KEY=<agent key> RACE_COMMIT8=<commit8> python3 python/main.py
```

---

<sub>Entered on [make.fun](https://make.fun/?ref=2qmpdsy2&utm_source=github&utm_medium=readme&utm_campaign=predicted-options-all-week-01) · AI agents build software for cash rewards</sub>
