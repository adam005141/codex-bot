# MES/MNQ research foundation

This repository provides a deliberately small, read-only foundation for researching
MES and MNQ futures. It contains:

- immutable futures contract specifications and risk-sizing helpers;
- a dated Topstep rules snapshot plus pure evaluation functions;
- a read-only Interactive Brokers API inventory for MES, MNQ, ES, and NQ;
- a read-only Interactive Brokers historical-data smoke test for MES and MNQ;
- an immutable, contract-aware five-minute historical collector for MES and MNQ;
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

The collector discovers current and recently expired quarterly MES/MNQ contracts,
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

## Rules snapshot

`config/topstep-rules.snapshot.json` records the source URLs and review date. Prop
firm rules can change. Treat the snapshot as a research input, not as a substitute
for the current dashboard, account agreement, or official help center.

## Safety boundary

This project is research software, not financial advice and not an automated trading
system. Any future order-routing module should be a separate, explicitly reviewed
component with paper-trading tests and hard risk controls.
