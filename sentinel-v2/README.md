# Sentinel V2 — BTC 15-minute research console

An independent paper-only research prototype inspired by visible behavior in the supplied Alter video, **not** Alter source code, a copy of its interface, or a verified profitable system. It has no code path for sending a real-money order. The main logic runs locally or on a continuously running server without an LLM or paid AI model.

## Start on Windows

1. Extract this ZIP into a folder. Install Python 3.11 or newer if it is not already installed.
2. Double-click `START-DEMO.bat`.
3. Open http://127.0.0.1:8000 in a browser (refresh once if the page opens before the service). Keep the command window open.
4. The **SYNTHETIC DEMO** banner is intentional. The deterministic synthetic price path runs at 30× speed; all demo balances and results are fictional.

To try the **live-data paper-only mode**, close the demo window and double-click `START-LIVE-PAPER.bat`. It requires an authenticated read-only official BRTI feed in addition to public exchange data and may spend time warming up. Never interpret synthetic results as proof of trading performance.

Mac/Linux or another terminal:
```sh
python3 app.py --mode demo
# OR
python3 app.py --mode live
```
Demo mode needs no API keys; live mode requires the official BRTI credentials and dependencies below. A full demo window can take about 30 seconds; it does not force an entry.

## What is implemented

- BTC 15-minute contract detection (series `KXBTC15M`); market must be active, have a supplied settlement strike, and match a 15-minute window.
- Public Coinbase & Kraken spot trade tape: deduplicated aggressive notional, 10s buy/sell imbalance, volume relative to prior six 10s buckets, recent timestamps and feed gap gating.
- Coinbase completed minute history with 180 contiguous minutes required, SQLite candle persistence, 1/5/15/60m returns, prior 30-bar support/resistance, breakout/retest and sweep/reversal confirmation.
- Experimentally estimated probability using an arithmetic Brownian final-minute average approximation, recent realized volatility, distance from the published strike and time remaining. Does not claim Alter's proprietary formula.
- Required authenticated official BRTI index feed in live mode. No Coinbase fallback for model price. Probability calculations still approximate index volatility from Coinbase; the model is experimental rather than a guaranteed forecast.
- Five independent research strategies: combined, trend continuation, breakout confirmation, sweep, and order flow.
- YES/NO/WAIT, no trade quota, no entry in first 30s or last 65s, a 70¢ quote ceiling and minimum 5 percentage point estimated net edge.
- Virtual $500 per strategy and at most $10/2% of available equity virtual risk per entry; one fill per strategy per window. No real orders or account balance access.
- Depth-based delayed paper fills, rechecking the signal after the quote, estimated taker fees and partial available depth. Actual queue position and fills are unknown.
- Quote snapshot attempt at 250/500/1000/3000/5000 ms. Timing windows can be missed, particularly with REST polling; missing quotes stay missing. The synthetic demonstration separately labels quote observations as synthetic.
- Paper settlement only from a finalized Kalshi yes/no outcome in live mode. Voids/other outcomes remain unresolved instead of making up a result.
- Independent ledgers with closed/open count, profit after estimated fees, win rate, realized max drawdown, and selected-trade Brier score. Includes minute research observations and audit CSV/ZIP exports.
- Responsive dashboard with BTC reference-price chart, countdown, confluence, order flow, gates, journal and decision log.

## Execution diagnostics (V2.2)

- Candle refresh targets the minute boundary and retries missing completed candles every four seconds, with error backoff. The 180 consecutive completed candle gate is unchanged; no forward-filling.
- Read-only authenticated Kalshi order-book WebSocket supplies validated snapshot/delta updates for the current BTC 15-minute market, with sequence and exchange timestamp validation, crossed-book exclusion and REST fallback. No private order subscription or trading commands. After gaps, wait for a fresh snapshot. A paper fill still needs a genuine post-signal quote at least one second later and the original strategy/edge conditions must remain valid.
- Preserve one unavailable and one ready research observation per minute instead of recording only at the invalid minute boundary. Both sides' exact gates and no-fill reasons are exported; heartbeats include quote transport, signal/fill/rejection counts, and a separate 3-percentage-point diagnostic count. The 3pp diagnostic is a counter only (not simulated fills or performance); all five actual paper strategy gates remain at 5pp.
- Verify new live stream behavior after deploy. REST is an honest fallback if the stream is unavailable; no quote is fabricated.

## Required official BRTI price source

This BRTI-specific branch runs **official index paper research only** in live mode. It will wait if the index is missing, stale, or inaccessible. The dashboard shows BRTI and Kalshi's provided trailing 60-second average, including the number of observed ticks. Supporting Coinbase/Kraken tape and Coinbase candle indicators remain separate.

For a Kalshi account with access to CF Benchmarks streaming market data, install:
```sh
python -m pip install -r requirements-index.txt
```
Set environment variables privately before launching:
- `KALSHI_API_KEY_ID`: the API key ID permitted to access market-data feeds.
- `KALSHI_PRIVATE_KEY_PATH`: absolute path to your Ed25519 or RSA private key PEM, kept outside the repository.
- `SENTINEL_DATA_DIR`: optional durable directory for SQLite history.
- `SENTINEL_DASHBOARD_PASSWORD`: optional password for web dashboard and exports; basic-auth username is `sentinel`. Use HTTPS when hosting.

The authenticated index connection only subscribes to `cfbenchmarks_value` for BRTI. It never subscribes to orders or places orders. If index credentials are configured but the feed is unreachable, the bot waits. Do not paste secrets in chats or source code. The official-index ledger uses live-index.sqlite3; the original proxy ledger is not reused. Demo gets a new database each launch.

### Render deployment (after source is uploaded)

This ZIP contains a complete Python web service; deploy its **contents** from the root of a GitHub repo, or as a subdirectory with Render Root Directory set to that subdirectory. Do not overwrite your current deployed branch without reviewing it first. Staged branch: `sentinel-v2-brti`; Render Root Directory stays `sentinel-v2`.

A single-instance Python web service can use:
- Build command: `pip install -r requirements.txt && python -m unittest discover -s tests -v`
- Start command: `python app.py --mode live --host 0.0.0.0`
- Health check: `/healthz` (process liveness only; check `/api/state` for actual feed health)
- Uses Render's assigned `PORT` automatically.
- In Render Environment, add `KALSHI_API_KEY_ID`, add a Secret File named `kalshi.key` holding your private PEM, and set `KALSHI_PRIVATE_KEY_PATH=/etc/secrets/kalshi.key`. Never commit a key. Save only while preserving an ongoing test, then intentionally switch to the staged branch and deploy.
- Configure a private dashboard password before sharing the hosted link if you want to restrict access.

A free web service can sleep and discard local filesystem changes. A long-running forward paper research session needs an always-on service and durable storage. If selecting a paid instance/disk, review pricing and confirm first. Set `SENTINEL_DATA_DIR` to the persistent disk's mount path; do not point it at a build-time directory. Run only one application instance with this SQLite ledger.

No Render resources have been created or modified by this package. Once live, verify the dashboard shows recent real-data timestamps, an actual active BTC market with a supplied strike, healthy feeds, correct book prices/size, and live mode (not synthetic). Verify a real official result settles a paper observation before interpreting any metrics.

## Tests and validation

Run:
```sh
python -m unittest discover -s tests -v
```
Tests verify probability symmetry/distance/time effects, final-minute prefix gating, binary book conversion, fee rounding, budget/depth and edge constraints, contiguous history, stale/unhealthy and late trade rejection, official market parsing, paper-only unique insert and settlement, mode isolation and a mocked end-to-end signal/delayed-fill/settlement.

During development the Python tests, demo API and downloadable audit ZIP were verified locally. Live API access from the development workspace timed out, so **the live integration and authenticated index feed are not end-to-end verified**. The frontend JavaScript passed syntax checks; a headless browser could not start in the development workspace, so the responsive layout is not visually verified.

## Deliberate limitations

This first implementation is BTC only and two spot venues, rather than the four assets and nine feeds visible in Alter. It omits options, derivatives, news, machine learning memory, and alternate-market pricing. The quote transport uses a read-only sequence-checked WebSocket with bounded REST fallback; server-side local observation still differs from execution latency. No guarantee exists that a quote received is still available; a 250ms observation may be missing. The simplified probability is uncalibrated, uses proxy volatility, ignores drift and non-normal tails, and does not establish an edge. The final-minute probability uses the exchange-provided quarter-hour window average and verified count, rather than an unverified reconstructed index; new paper entries remain disabled before then. Feed failures produce WAIT. Demo results are not live performance.

Thresholds, risk limit, and independent strategy filters are experimental choices, not recovered Alter settings. Fee calculations are simplified standard taker estimates using a discovered series multiplier when available and conservatively rounding per price level. Check actual fee schedules and market rules before interpreting P&L. The application never uses real funds.

For credible research, collect hundreds of out-of-sample settled observations, evaluate calibration and realized net P&L by source/strategy, account for dependence across windows, and stress spread, latency, fees, and missing quotes.

## Data source references

- [Kalshi market data](https://docs.kalshi.com/api-reference/market/get-markets)
- [Kalshi orderbook](https://docs.kalshi.com/api-reference/market/get-market-orderbook)
- [Kalshi market result](https://docs.kalshi.com/api-reference/market/get-market)
- [Kalshi crypto settlement](https://help.kalshi.com/en/articles/13823838-crypto-markets)
- [Kalshi CF Benchmarks WebSocket](https://docs.kalshi.com/websockets/cfbenchmarks-value)
- [Kalshi fees](https://kalshi.com/fee-schedule)
- [Coinbase trades](https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-trades)
- [Kraken recent trades](https://docs.kraken.com/api-reference/market-data/get-recent-trades)
