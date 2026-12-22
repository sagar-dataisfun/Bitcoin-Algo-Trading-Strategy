# BTC AutoTrader

An independent **paper-only** Bitcoin spot trader for research and testing. The original repository notebook and historical dataset are unchanged. The dashboard starts a separate ₹1,00,000 INR simulation. Live BTC/USDT candles are translated using the latest Coinbase USDT/INR reference rate, with CoinGecko fallback. Each chart applies one rate across its window. Each fill retains the INR value at execution. A failed quote blocks simulation ticks. Historical replay and synthetic mode use a fixed illustrative ₹90 per USDT. CLI research runs in source quote units. No real orders, API keys, paid services, or leverage are supported.

## Run locally (Windows / macOS / Linux)

Install Python 3.10+; the core application requires no pip packages.

```bash
cd autotrader
python server.py
```

Open http://127.0.0.1:8000. A fresh account starts **stopped** in live BTC/USDT mode and loads public Kraken OHLC data automatically, including the currently forming candle. Click Start to run paper orders. No API key or secret is required for Kraken public market data; no private/order endpoint is used. The prior Binance feed returned HTTP 418 on the Render deployment, so it was replaced rather than bypassing the ban. Select **Repository BTC CSV** and apply/reset the paper account to replay the original 15,195 four-hour historical candles (2018–2024), or use the explicitly synthetic demo. Repository replay starts with 100 completed warm-up candles; historical prices are not current prices. If live data fails the displayed data is marked stale and paper execution pauses; there is no silent synthetic fallback.

The worker evaluates a repository candle every five seconds in replay mode and polls live or synthetic data every 30 seconds. Start/Stop wake the worker immediately. Replay uses completed-candle signals and next-bar open fills, followed by a close mark; live mode uses the latest forming candle close (signals use only completed bars); synthetic mode uses the synthetic price with configurable slippage and fees. The dashboard shows timestamped data, signal, trade, hold, risk, control, error and backtest events. Live mode previews data while stopped without placing paper orders. The OHLC candlestick chart displays volume, a forming candle marker, price line and B/S markers at simulated fill prices. Hover a candle to see open/high/low/close, volume and fills. Trade log beneath the chart shows timestamp, side, price, fees and reason. Kraken historical backtests are limited to its returned completed candle history (up to 720). The dashboard refreshes every three seconds. SQLite saves balances, fills and history; restarting the process preserves the account but requires explicit Start. Stop pauses order simulation and risk evaluation; open paper positions are retained.

## Features
- Default adapted original notebook strategy, with Tenkan 9 / Kijun 5 / Span B 10, causal lag comparisons and Wilder-style RSI. The notebook contains a future-looking Chikou calculation and an invalid exit expression, so the adaptation avoids lookahead and omits the invalid condition. Original files are preserved. Standard EMA/MACD/RSI and Ichimoku/RSI strategies remain available.
- Position size, estimated fees, slippage, stop-loss, take-profit and account peak drawdown halt.
- Same-entry-bar restriction; no leverage, shorting or real money.
- Historical/live/demo dashboard, immediate chart preview, Start/Stop controls, activity log, trade CSV export and 1,000-candle backtest.
- Historical repository CSV backtest and optional Random Forest directional research.
- Local database ignored by Git.

## Historical research

From the autotrader directory:

```bash
python research.py --strategy notebook
python research.py --limit 0
python research.py --demo
```

The CSV datetime column is interpreted as UTC. Rows must have unique ascending timestamps. The included dataset is historical, not current. The default run uses the latest 1,000 rows; use --limit 0 for the full CSV. Backtesting enters using the previous completed candle signal and next candle open; risk uses the open, then the candle range (stop first if both touched), then close. Benchmark is a simple unfee-adjusted buy-and-hold return over the evaluated period. Ending open positions are marked at the last close, not liquidated.

Optional separate ML evaluation (not used for orders):

```bash
python -m pip install -r requirements-ml.txt
python research.py --demo --ml
python research.py --ml --limit 1000
```

The Random Forest uses causal technical features and a chronological holdout, with a one-observation embargo at the split. It reports directional accuracy against a majority-class baseline, not profitability. No model has been validated for real-world execution.

## Tests

From repository root:

```bash
python -m unittest discover -s autotrader/tests -v
node autotrader/tests/test_chart.js
```

## Docker (optional)

From repository root:

```bash
docker build -f autotrader/Dockerfile -t btc-autotrader .
docker run --rm -p 127.0.0.1:8000:8000 -e PAPER_DASHBOARD_PASSWORD -v btc-paper:/data btc-autotrader
```

Set PAPER_DASHBOARD_PASSWORD (at least 16 characters) in your shell before running Docker. The default username is trader. The Docker commands are provided but Docker deployment was not tested.

## Deploy to Render

The repository root contains a Render Blueprint (render.yaml) for a free preview service:
1. Sign in to https://dashboard.render.com and choose New > Blueprint.
2. Connect this GitHub repository and select main.
3. Inspect the planned changes: one free Python web service, no paid resources. Deploy.
4. Once live, open the service's displayed onrender.com URL. The browser requests HTTP Basic authentication. Username is trader; find PAPER_DASHBOARD_PASSWORD in the service's Environment tab. The Blueprint generates the password automatically; never commit it to Git.
5. Start a paper session after signing in. /health is public for Render uptime checks; all other pages/API routes require authentication.

Render terminates HTTPS; do not send the dashboard password to an unsecured HTTP endpoint. The app intentionally refuses to start on a non-loopback host without a password. Local development on 127.0.0.1 can remain password-free.

Free Render services sleep after inactivity and their local filesystem is ephemeral. Paper-trade history may disappear on sleep/redeploy/restart and the strategy does not run 24/7 on the free plan. Export CSV before relying on a session's history. A paid service and persistent storage would be a separate decision; the Blueprint does not provision those resources. The app is a single-user prototype, without production monitoring or multi-worker coordination.

## Limitations

Polling and candle sampling can miss price moves. There is no order book, partial-fill, market-impact, taxes or true execution simulation. A stop or drawdown threshold is not a guarantee; fills may be worse. State is stored as a single SQLite JSON snapshot and is not optimized for indefinite high-volume operation. Strategies and settings are illustrative, not investment recommendations. Past or simulated returns cannot establish future returns.


## Execution audit

Entry checks show the last completed candle. A signal can stay unchanged across ten 30-second polls of a five-minute candle. A sell signal with no position cannot open a short. Only a BUY can open the single allowed position. The isolated diagnostic uses a temporary account with the same settings and one reference price. Its two forced test fills never enter session history. The test does not validate a strategy.

Run python compare.py from autotrader to compare fixed rules with 10% allocation, 0.10% per-side fees and 0.05% per-side slippage. Each window starts fresh with 78 warmup bars. Historical results below use the repository CSV. Returns are on total account equity in source quote units, before taxes, with no historical FX changes. These comparisons are descriptive, with no parameter optimization or independent forward validation.

| Four-hour window | Notebook | EMA trend | Ichimoku | 20-bar breakout |
| --- | ---: | ---: | ---: | ---: |
| 2018–2020 | -0.446% | -3.537% | +3.487% | +0.928% |
| 2021–2022 | -3.217% | -6.923% | -9.727% | -1.254% |
| 2023–10 Dec 2024 | +3.879% | -3.819% | -3.831% | +2.925% |

The breakout option requires a close above the preceding 20 highs, positive EMA alignment and at least average volume. A close below the prior 10 lows is its strategy exit. Live risk checks use sampled prices, so between-poll moves can be missed. Backtests assume next-open execution and idealized barrier fills with slippage. There is no assurance of profitability.
