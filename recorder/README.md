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
