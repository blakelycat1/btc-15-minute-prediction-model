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

`autotrader.py` runs a $100 paper account on the 10-14 minute orders that fill: 10% of the balance per bet, with no daily loss
limit. A stop after 3 losses in a New York day ran until 4:00 PM ET on Dec 23, 2026 (`STOP_UNTIL`); bets it skipped stay skipped.
A second account makes the same bets at 3%.
It counts markets closing after 2:00 PM ET on Dec 23, 2026. The final-minute signal was traded for one market that day (3:15 PM) and
then switched off with `FINAL_UNTIL`; that bet stays in the account. The final-minute paper test itself still runs.
`/auto` returns both accounts. No order code and no exchange login.
