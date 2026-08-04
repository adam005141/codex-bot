# Futures portfolio research foundation

This repository provides a deliberately small, read-only foundation for futures
research. It contains:

- immutable futures contract specifications and risk-sizing helpers;
- a dated Topstep rules snapshot plus pure evaluation functions;
- a read-only Interactive Brokers API inventory for MES, MNQ, ES, and NQ;
- a read-only Interactive Brokers historical-data smoke test for MES and MNQ;
- an immutable, contract-aware five-minute historical collector for the grinder and
  commodity-ORB universes;
- a deterministic, strategy-neutral backtest engine with explicit execution costs;
- separate daily RSI-2 grinder and long-only commodity ORB research modules;
- unit tests that run without a broker connection.

It does **not** place, modify, or cancel orders. The IBKR inventory does not request
accounts, balances, positions, executions, or open orders. It only performs the API
handshake and requests futures contract details.

## Set up

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install -e ".[test]"
py -m pytest
```

Install the optional IBKR Python API only on the machine that will connect to Trader
Workstation or IB Gateway:

```powershell
py -m pip install -e ".[ibkr]"
```

## Run the read-only IBKR inventory

Enable API connections in TWS/IB Gateway, use a paper-trading endpoint, and select
**Read-Only API** in the broker settings. The common paper ports are 7497 for TWS and
4002 for IB Gateway; confirm the value in your own application.

```powershell
.\scripts\ibkr-api-inventory.ps1 -Port 4002 -Python py
```

The command writes `artifacts\ibkr-api-inventory.json`. It returns a non-zero exit
code unless the API handshake completes and contract details are returned for all
four requested symbols.

## Run the read-only historical-data smoke test

After the inventory qualifies, verify historical-data permissions and session
completeness against the current September 2026 micro contracts:

```powershell
.\scripts\ibkr-historical-smoke.ps1 -Port 4002 -Python py
```

The command requests three days of five-minute `TRADES` bars for `MESU6` and
`MNQU6`, restricted to regular trading hours. It qualifies only when both symbols
return valid OHLCV data and the same complete 90-bar IBKR RTH session (09:30 through
16:55 ET). Informational IBKR
farm-status messages are retained but do not fail qualification; entitlement,
contract, pacing, and other API errors do.

Each result is written once under `artifacts\ibkr-historical-smoke\` with a UTC
timestamp in its filename. Existing raw results are never overwritten. Override the
local symbols after the front contract rolls:

```powershell
.\scripts\ibkr-historical-smoke.ps1 `
    -MesLocalSymbol MESH7 `
    -MnqLocalSymbol MNQH7 `
    -Port 4002 `
    -Python py
```

## Collect contract-aware historical data

The collector discovers current and recently expired contracts,
uses fixed one-week requests for five-minute bars, and writes every IBKR
response once beneath a unique run directory. The default derived dataset uses the
cash-index session from 09:30 inclusive through 16:00 exclusive in
`America/New_York`, requiring 78 bars per complete session:

```powershell
.\scripts\ibkr-historical-collect.ps1 `
    -Days 30 `
    -Port 4002 `
    -Python py
```

Select a research universe explicitly. Micro natural gas, silver, and copper use
the full-size `NG`, `SI`, and `HG` contracts as price proxies while retaining micro
contract economics in the backtest:

```powershell
.\scripts\ibkr-historical-collect.ps1 `
    -Symbols 'MES,MNQ,M2K,MYM,MGC,MCL,MNG,SIL,MHG' `
    -Days 30 `
    -Port 4002 `
    -Python py
```

The explicit default roll policy switches to the next quarterly contract eight
calendar days before the expiring contract's last trade date. Override the date
range, session policy, or roll offset when research requirements differ:

```powershell
.\scripts\ibkr-historical-collect.ps1 `
    -StartDate 2026-06-01 `
    -EndDate 2026-08-03 `
    -RollDays 8 `
    -SessionPolicy cash_index `
    -Port 4002 `
    -Python py
```

Each `artifacts\ibkr-historical\runs\<run-id>` directory contains:

- `raw\contract-discovery\`: the immutable contract-detail responses;
- `raw\MES\` and `raw\MNQ\`: one immutable JSON response per historical request;
- `derived\`: session-filtered continuous CSV files plus validation summaries;
- `manifest.json`: request parameters, roll schedule, artifact inventory, errors,
  and the final qualification verdict.

IBKR retains expired-futures history for a limited window. The collector caps one
run at 730 calendar days, uses `includeExpired` for contract history, sends requests
sequentially, and applies a configurable pause between them. A timeout or explicit
pacing violation gets at most one retry after a 15-second backoff; every failed and
successful attempt remains a separate raw artifact. Raw IBKR RTH bars are never
rewritten; session filtering and stitching happen only in derived artifacts.

## Use the shared backtest engine

The shared engine consumes a collector-derived CSV and validates the data boundary
again before simulation. The default contract requires one symbol, strictly
increasing five-minute timestamps, one local futures contract per session, and 78
contiguous bars beginning at 09:30 ET:

```python
from mes_mnq.backtest import BacktestConfig, load_derived_bars, run_backtest

bars = load_derived_bars(
    "artifacts/ibkr-historical/runs/<run-id>/derived/MES-5min-cash_index.csv"
)
result = run_backtest(
    bars,
    strategy,
    BacktestConfig(
        starting_equity="50000",
        commission_per_contract_per_side="1.25",
        slippage_points="0.25",
    ),
)
```

Strategies receive only the current and prior bars. A signal created after a bar
closes can first fill on a later bar, preventing same-bar lookahead. Market and stop
orders receive adverse configured slippage; limit fills never violate their limit.
If a stop and target are both reachable inside one OHLC bar, the engine uses the
stop, because the intrabar path is unknown. Positions flatten at each session end by
default and always flatten before a local-contract roll and at the end of the data.

The engine provides market, stop, and limit entries, attached stop/target exits,
next-bar market exits, a trade ledger, a mark-to-market equity curve, and core
performance metrics. It does not contain grinder or ORB rules. Those strategies are
separate consumers and must report separate results and validation gates.

## Run the separate strategy portfolios

The grinder and ORB are different jobs and are never blended into one scorecard:

- grinder: `MES,MNQ,M2K,MYM,MGC`, daily RSI-2 mean reversion, next-session-open
  entry, one-session hold, and a budget-capped ATR stop;
- commodity ORB: `MCL,MNG,SIL,MHG,MGC`, 30-minute bars, a 60-minute opening range,
  long-only breakout, structural stop, and ride to cash close.

After a collector run containing the appropriate symbols:

```powershell
.\scripts\portfolio-research.ps1 `
    -RunDirectory '.\artifacts\ibkr-historical\runs\<run-id>' `
    -Jobs 'grinder,orb' `
    -Python py
```

The command creates `derived\portfolio-research.json` without changing any raw
broker response. The ORB report applies a pre-declared edge gate: at least 100
trades across three symbols, full and second-half profit factor at least 1.20,
non-negative yearly totals, and profit factor at least 1.10 after dropping the 20
best trades. It deliberately cannot pass until the trailing-drawdown blow-rate gate
is also supplied. Monte Carlo and account sizing remain blocked until all gates pass.

The grinder needs at least 200 complete common sessions for its SMA warm-up. A
shorter exact-futures run is a pipeline check, not a profitability revalidation.

## Rules snapshot

`config/topstep-rules.snapshot.json` records the source URLs and review date. Prop
firm rules can change. Treat the snapshot as a research input, not as a substitute
for the current dashboard, account agreement, or official help center.

## Safety boundary

This project is research software, not financial advice and not an automated trading
system. Any future order-routing module should be a separate, explicitly reviewed
component with paper-trading tests and hard risk controls.
