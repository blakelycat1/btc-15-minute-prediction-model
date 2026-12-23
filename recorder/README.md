# Price-delay recorder

Records the official BTC index, Kalshi best bid/ask, Coinbase spot and two Bitcoin futures prices five times a second.
It has no order code and cannot trade. Separate from Sentinel V3.

Render: branch `recorder`, root directory `recorder`, start `python recorder.py`, disk mounted at `/var/data`.
Variables: `RECORDER_DATA_DIR=/var/data`, `KALSHI_API_KEY_ID`, `KALSHI_PRIVATE_KEY_PATH` (secret file, read-only market data).

Check `/status`. Hourly files are listed at `/files`. Analyze with `python analyze.py FOLDER`, or open `/analysis` (read-only, refreshed at most every 10 minutes).
