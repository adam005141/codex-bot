# MES/MNQ research foundation

This repository provides a deliberately small, read-only foundation for researching
MES and MNQ futures. It contains:

- immutable futures contract specifications and risk-sizing helpers;
- a dated Topstep rules snapshot plus pure evaluation functions;
- a read-only Interactive Brokers API inventory for MES, MNQ, ES, and NQ;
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

## Rules snapshot

`config/topstep-rules.snapshot.json` records the source URLs and review date. Prop
firm rules can change. Treat the snapshot as a research input, not as a substitute
for the current dashboard, account agreement, or official help center.

## Safety boundary

This project is research software, not financial advice and not an automated trading
system. Any future order-routing module should be a separate, explicitly reviewed
component with paper-trading tests and hard risk controls.

