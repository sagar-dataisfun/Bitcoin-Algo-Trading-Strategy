# BTC AutoTrader

An independent **paper-only** Bitcoin spot trader for research and testing. The original repository notebook and historical dataset are unchanged. All values are denominated in USDT (not INR or USD). No real orders, API keys, paid services, or leverage are supported.

## Run locally (Windows / macOS / Linux)

Install Python 3.10+; the core application requires no pip packages.

```bash
cd autotrader
python server.py
```

Open http://127.0.0.1:8000. The server starts **paused**, with explicitly synthetic demo data selected. Click Start to run the simulation. For real public Binance price data, pause, select **Binance · live public data**, apply/reset the paper account, then Start. This does not place exchange orders or need credentials. API access depends on your region/network. No synthetic fallback is used when live data fails.

The worker polls every 30 seconds independent of the open browser, while the Python server is running. Signals use completed candles; the simulated fill uses the fetched ticker with configurable slippage and fees. The dashboard refreshes every three seconds. SQLite saves balances, fills and history; restarting the process preserves the account but requires explicit Start. Pause stops all simulation activity, including risk evaluation; open paper positions are retained.

## Features
- EMA/MACD/RSI or Ichimoku/RSI long-only strategies; Bollinger, ATR and volume indicators displayed.
- Position size, estimated fees, slippage, stop-loss, take-profit and account peak drawdown halt.
- Same-entry-bar restriction; no leverage, shorting or real money.
- Live/demo dashboard, account controls, trade CSV export and 1,000-requested-candle backtest.
- Historical repository CSV backtest and optional Random Forest directional research.
- Local database ignored by Git.

## Historical research

From the autotrader directory:

```bash
python research.py --strategy ichimoku
python research.py --limit 0
python research.py --demo
```

The CSV datetime column is interpreted as UTC. Rows must have unique ascending timestamps. The included dataset is historical, not current. The default run uses the latest 1,000 rows; use --limit 0 for the full CSV. Backtesting enters using the previous completed candle signal and next candle open; risk is evaluated at sampled open and close only. Benchmark is a simple unfee-adjusted buy-and-hold return over the evaluated period. Ending open positions are marked at the last close, not liquidated.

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
```

## Docker (optional)

From autotrader directory:

```bash
docker build -t btc-autotrader .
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
