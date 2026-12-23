# Price-delay recorder

Records the official BTC index, Kalshi best bid/ask, Coinbase spot and two Bitcoin futures prices five times a second.
It has no order code and cannot trade. Separate from Sentinel V3.

Render: branch `recorder`, root directory `recorder`, start `python recorder.py`, disk mounted at `/var/data`.
Variables: `RECORDER_DATA_DIR=/var/data`, `KALSHI_API_KEY_ID`, `KALSHI_PRIVATE_KEY_PATH` (secret file, read-only market data).

Check `/status`. Hourly files are listed at `/files`. Analyze with `python analyze.py FOLDER`, or open `/analysis` (read-only, refreshed at most every 10 minutes).

## Final-minute paper test

`finalminute.py` scores one frozen rule on the same five-a-second samples: with 60 to 30 seconds left, paper-buy a side
when Kalshi's ask is more than 1 cent (after the taker fee) below the odds from the part of the settlement average already known.
Paper only. `/finalminute` returns the results; the bot's dashboard shows them. Markets closing before 11:00 AM ET on
Dec 23, 2026 were used to find the rule and are never counted. The 1.0-second price decides the test, at 100 settled bets.

## 10-14 minute paper test

`early.py` checks each market at 14, 13, 12, 11 and 10 minutes left. When Kalshi's middle price is more than 4 points away from
the odds implied by Coinbase's price, the strike and recent volatility, it paper-places one limit order at the best bid of the cheap side,
cancels it after 60 seconds and holds any fill to settlement. A fill counts only if the other side's price reaches the order. No fee applies to
resting orders in this series. `/early` returns the results. Markets closing before 12:00 PM ET on Dec 23, 2026 were used to find
the rule and are never counted. Judge it at 1,200 settled fills (several weeks).

## Auto trader (paper)

`autotrader.py` runs a $100 paper account on both signals: every 10-14 minute order that fills, and every final-minute paper bet
(1-second price, taker fee included, never more contracts than were for sale). 10% of the balance per bet, so up to 20% on one market
when both hit it. Done for the New York day after 3 losses across both; an open bet counts as a possible loss, so it is never more than 3.
A second account makes the same bets at 3% for comparison. The 10-14 minute bets count for markets closing after 2:00 PM ET on
Dec 23, 2026, the final-minute bets after 3:00 PM. `/auto` returns both accounts. No order code and no exchange login.
