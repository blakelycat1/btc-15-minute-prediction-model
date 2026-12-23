# Sentinel V3 — BTC 15-minute prediction research

An independent **prediction-only** research service, not the Alter bot or a copy of its proprietary model. No real or simulated entries are submitted. The old V2.2 probability is retained as a comparison. Historical paper ledgers may be exported, but no new paper positions are created.

## Live model

- Uses actual Kalshi BTC 15-minute market strike and official CF Benchmarks BRTI, including the 5Hz channel when available and the official 1Hz channel as fallback. No exchange spot substitute.
- Estimates the direction of the final 60-second BRTI average relative to the market strike, using real adjacent one-second index changes (minimum 100 slow and 35 fast changes). Missing observations are never forward-filled. The final-minute model uses the verified official quarter-hour prefix.
- Fixed, experimental three-component combination: volatility only (50%), shrunk momentum (30%), microstructure (20%). Public Coinbase and Kraken websocket trade flow is optional; when unavailable, the microstructure drift is neutral. Book midpoint is only a benchmark.
- Displays YES/NO probabilities, expected final average, price/strike, direction and feed health, all without requiring a tradable price or trade gate.
- Registers the first valid prediction in each prespecified 3-second window just below 840, 720, 540, 360, 180, 60, 45 and 15 seconds remaining. No later revision; one record per market/horizon. Actual finalized Kalshi outcomes alone grade forecasts. Missing/void outcomes stay unresolved. Reports per-horizon directional accuracy and Brier score on all V3 forecasts, and separate paired V2/V3/market midpoint Brier scores when all were present. Exact 50/50 predictions count as not correct. No synthetic data counts toward live accuracy.
- Fixed untrained weights, approximate diffusion model and estimated expected average; forward evaluation is needed. Multiple checkpoints on the same contract are dependent, and two hours yields only about eight distinct markets. Not proof of superiority or a profitable approach.

## Run

```sh
pip install -r requirements.txt
python -m unittest discover -s tests -v
python app.py --mode live --host 0.0.0.0
```
The service uses Render's assigned PORT. Leave existing key configuration private: KALSHI_API_KEY_ID and KALSHI_PRIVATE_KEY_PATH=/etc/secrets/kalshi.key. Do not commit any key or expose credentials. SENTINEL_DATA_DIR must point inside a mounted persistent disk (e.g. /var/data); otherwise all history is lost on every deploy. The dashboard warns when storage is not persistent. Only authenticated index and read-only market-data endpoints are used. The dashboard supports optional SENTINEL_DASHBOARD_PASSWORD. Demo mode is clearly synthetic; it cannot create or grade live V3 forecasts.

## Data and audit

- /healthz: process liveness, not data health
- /api/state: actual feed/forecast state; V3 is under v3
- /api/v3/audit.zip: forecast CSV with raw recorded probability components, time, result, and model metadata
- /api/audit.zip: historical V2.2 ledger/audit
- python replay_scores.py <forecast-audit.zip>: independently score archived paired forecasts with recorded actual outcomes, not a historical backtest

## Data source docs

- https://docs.kalshi.com/websockets/cfbenchmarks-value
- https://docs.kalshi.com/websockets/cfbenchmarks-value-5hz
- https://help.kalshi.com/en/articles/13823838-crypto-markets
- https://docs.cdp.coinbase.com/exchange/websocket-feed/channels
- https://docs.kraken.com/exchange/api-reference/spot-websocket-v2/trade

## V3.1 candidate (branch `sentinel-v3.1-candidate`, not deployed)

`v31.py` is a scoring-only candidate: V3's volatility-only forecast with Student-t
(5 df) tails in the last 7 minutes, and no momentum or order-flow drift. It is not
wired into `app.py`, so nothing on Render changes. To compare it with V3 on V3's
real settled forecasts, download V3's audit zip and run:

    python replay_v31.py sentinel-v3-paper-audit.zip
