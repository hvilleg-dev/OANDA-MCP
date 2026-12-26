# OANDA MCP Server

**Model Context Protocol (MCP) server and REST API for the OANDA v20 Trading API, with a built-in web dashboard.**

[![CI](https://github.com/hvilleg-dev/OANDA-MCP/actions/workflows/ci.yml/badge.svg)](https://github.com/hvilleg-dev/OANDA-MCP/actions/workflows/ci.yml)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](https://www.gnu.org/licenses/gpl-3.0)
![Release](https://img.shields.io/badge/release-v4.2.0-brightgreen)
![Python](https://img.shields.io/badge/python-3.11-blue)

**[Documentación en Español](./README.es.md)**

![OANDA MCP Dashboard — Overview](docs/images/dashboard-overview.png)

---

## Overview

OANDA MCP Server connects Claude (or any MCP client) and your own scripts to an OANDA account. It runs a FastAPI server that exposes:

- **7 MCP tools with 37 actions** for Claude Desktop, over SSE + JSON-RPC (`/sse`, `/messages`)
- **50+ REST endpoints** for account, market data, pricing, orders, trades, positions and transactions, documented with OpenAPI (Swagger UI and ReDoc)
- **A web dashboard** at `/dashboard` with live account data, open trades, positions, a real-time price stream, a circuit breaker panel and (with PostgreSQL) audit logs
- **Resilience**: circuit breaker, per-endpoint rate limiting and input validation before any call reaches OANDA
- **Optional PostgreSQL audit trail** of requests, orders, trades and errors

> ⚠️ Start with `OANDA_ENVIRONMENT=practice`. With `live`, orders are executed with real money.

---

## Dashboard

The dashboard is served by the same server at `http://localhost:8000/dashboard`. It refreshes every 30 seconds, and the Prices tab receives a live price stream.

The screenshots below were generated automatically with **simulated data** (see [Regenerating the screenshots](#regenerating-the-screenshots)). They contain no real account data.

| Tab | What it shows | Needs database |
|-----|---------------|:--------------:|
| **Overview** | Account bar (balance, NAV, P&L, margin), audit counters, circuit breaker panel, open positions, latest orders and errors | Counters, orders and errors only |
| **Trades → Open on OANDA** | Live open trades with entry, unrealized P&L, SL, TP and trailing stop | No |
| **Trades → Closed (DB)** | Closed trades and realized P&L from the audit log | Yes |
| **Orders** | Order audit log with type, units, SL/TP and status, filterable by instrument | Yes |
| **Errors** | Error log with HTTP code, message and OANDA reject reason | Yes |
| **Requests** | Every HTTP request with method, path, status and latency | Yes |
| **Account** | Full account details from OANDA | No |
| **Prices** | Real-time bid/ask stream (SSE) for FX majors, metals, energy and indices | No |

Every row has a `{ }` button that opens the raw OANDA response.

### Trades

| Open on OANDA | Closed (DB) |
|---|---|
| ![Open trades](docs/images/dashboard-trades-open.png) | ![Closed trades](docs/images/dashboard-trades-closed.png) |

### Orders and errors

| Orders | Errors |
|---|---|
| ![Orders log](docs/images/dashboard-orders.png) | ![Errors log](docs/images/dashboard-errors.png) |

### Requests and account

| Requests | Account |
|---|---|
| ![Requests log](docs/images/dashboard-requests.png) | ![Account details](docs/images/dashboard-account.png) |

### Real-time prices

![Real-time price stream](docs/images/dashboard-prices.png)

### Regenerating the screenshots

`scripts/dashboard_demo.py` serves `dashboard.html` with simulated data (no OANDA credentials, no database, no connection to OANDA). `scripts/capture_dashboard.py` starts it, opens every tab in headless Chromium with Playwright and writes the PNG files to `docs/images/`.

```bash
pip install playwright
playwright install chromium
python scripts/capture_dashboard.py
```

To browse the demo yourself: `python scripts/dashboard_demo.py`, then open `http://127.0.0.1:8765/dashboard`.

---

## Quick Start

### Option 1: Python

```bash
python -m venv venv
# Windows: venv\Scripts\activate
# macOS/Linux: source venv/bin/activate

cp .env.example .env      # then fill in your OANDA credentials
pip install -r requirements.txt
python server.py
```

The server listens on port `8000` (change it with `PORT`).

### Option 2: Docker

```bash
docker build -t oanda-mcp .
docker run -p 8000:8000 --env-file .env oanda-mcp
```

### Option 3: Docker Compose (server + PostgreSQL)

```bash
docker-compose up
```

Compose starts PostgreSQL 16 and points the server at it, so every dashboard tab works.

### Where to go next

| Tool | URL | Format |
|------|-----|--------|
| **Dashboard** | http://localhost:8000/dashboard | Web page |
| **Swagger UI** | http://localhost:8000/docs | Interactive API docs |
| **ReDoc** | http://localhost:8000/redoc | API docs |
| **OpenAPI spec** | http://localhost:8000/openapi.json | JSON |
| **Health** | http://localhost:8000/health | JSON (OANDA, database and circuit breaker status) |
| **Metrics** | http://localhost:8000/metrics | JSON (in-memory performance stats) |

See [GETTING_STARTED.md](GETTING_STARTED.md) for a step-by-step guide.

---

## Connect to Claude Desktop

Add the server to your Claude Desktop MCP configuration:

```json
{
  "mcpServers": {
    "oanda": {
      "url": "http://localhost:8000/sse"
    }
  }
}
```

Restart Claude Desktop and the 7 OANDA tools appear. You can then ask, for example, *"What is my account balance and the current EUR/USD price?"*.

---

## MCP Tools

7 tools, 37 actions. Each tool takes an `action` argument. Full parameters are in [MCP_TOOLS_REFERENCE.md](MCP_TOOLS_REFERENCE.md), or call `GET /mcp/tools`.

| Tool | Actions |
|------|---------|
| `account` | `get`, `summary`, `instruments`, `changes`, `configure` |
| `instrument` | `candles`, `candles_account`, `orderbook`, `positionbook` |
| `pricing` | `get_price`, `get_prices`, `latest_candles` |
| `order` | `list`, `pending`, `get`, `place_market`, `place_limit`, `place_stop`, `place_mit`, `modify`, `cancel`, `tag` |
| `trade` | `list`, `list_open`, `get`, `close`, `modify`, `set_orders`, `tag` |
| `position` | `list_all`, `list_open`, `get`, `close` |
| `transaction` | `list`, `get`, `range`, `since` |

You can also call a tool over plain HTTP:

```bash
curl -X POST http://localhost:8000/mcp/call \
  -H "Content-Type: application/json" \
  -d '{"name": "account", "arguments": {"action": "summary"}}'
```

---

## REST API Endpoints

<details>
<summary><b>Show all endpoints</b></summary>

### Health and monitoring
- `GET /` — Basic health check
- `GET /health` — OANDA, database and circuit breaker status
- `GET /metrics` — Logging and performance metrics
- `GET /db-stats` — Database pool and cache statistics

### Account
- `GET /account` — Full account details
- `GET /account/summary` — Compact summary
- `GET /account/instruments` — Tradeable instruments
- `GET /account/changes` — Changes since a transaction ID
- `PATCH /account/configuration` — Update alias or margin rate

### Instruments (market data)
- `GET /instruments/{instrument}/candles` — Historical OHLCV candles
- `GET /instruments/{instrument}/candles/account` — Latest candle with units-weighted VWAP
- `GET /instruments/{instrument}/orderbook` — Order book
- `GET /instruments/{instrument}/positionbook` — Position book
- `GET /historical/{instrument}` — Daily candles shortcut (bid, mid and ask)

### Pricing
- `GET /price/{instrument}` — Current bid/ask
- `GET /pricing` — Prices for several instruments
- `GET /pricing/latest-candles` — Latest candles for several instruments
- `GET /pricing/stream` — Real-time price stream (SSE)

### Orders
- `GET /orders` — List orders
- `GET /orders/pending` — Pending orders
- `GET /order/{order_id}` — Order details
- `POST /order/market` — Market order
- `POST /order/limit` — Limit order
- `POST /order/stop` — Stop order
- `POST /order/mit` — Market-if-touched order
- `PATCH /order/{order_id}` — Modify order
- `PUT /order/{order_id}/client-extensions` — Tag order
- `DELETE /order/{order_id}` — Cancel order

### Trades
- `GET /trades` — List trades
- `GET /trades/open` — Open trades
- `GET /trade/{trade_id}` — Trade details
- `PATCH /trade/{trade_id}` — Modify stop loss / take profit
- `PUT /trade/{trade_id}/orders` — Set dependent orders (SL, TP, trailing stop)
- `PUT /trade/{trade_id}/client-extensions` — Tag trade
- `PUT /trade/{trade_id}/close` — Close trade (fully or partially)

### Positions
- `GET /positions` — All positions
- `GET /positions/open` — Open positions
- `GET /position/{instrument}` — Position details
- `POST /position/close/{instrument}` — Close position

### Transactions
- `GET /transactions` — Transaction history
- `GET /transaction/{transaction_id}` — Transaction details
- `GET /transactions/range` — Transactions in an ID range
- `GET /transactions/since/{transaction_id}` — Transactions since an ID

### Audit log (requires PostgreSQL)
- `GET /db/requests`, `GET /db/orders`, `GET /db/trades`, `GET /db/errors`, `GET /db/stats`

### Dashboard and MCP
- `GET /dashboard` — Web dashboard
- `GET /mcp` — MCP server info
- `GET /mcp/tools` — Tool list with input schemas
- `POST /mcp/call` — Direct tool call
- `GET /sse` — SSE endpoint for Claude Desktop
- `POST /messages` — JSON-RPC endpoint for Claude Desktop

</details>

---

## Configuration

Copy `.env.example` to `.env` and set your values. Never commit `.env`.

| Variable | Required | Default | Description |
|----------|:--------:|---------|-------------|
| `OANDA_API_KEY` | Yes | — | OANDA API token |
| `OANDA_ACCOUNT_ID` | Yes | — | OANDA account ID |
| `OANDA_ENVIRONMENT` | No | `practice` | `practice` (demo money) or `live` (real money) |
| `PORT` | No | `8000` | HTTP port |
| `DATABASE_URL` | No | empty in `.env.example` | PostgreSQL connection string; leave empty to run without the audit log |
| `SKIP_DB_INIT` | No | `false` | Skip database initialization |
| `USE_OPTIMIZED_POOL` | No | `false` | Use the optimized connection pool with query caching |
| `DB_POOL_MIN_SIZE` / `DB_POOL_MAX_SIZE` | No | `5` / `20` | Connection pool size |
| `DB_CACHE_ENABLED` | No | `true` | Query result caching |
| `CIRCUIT_BREAKER_THRESHOLD` | No | `5` | Consecutive failures before the breaker opens |
| `CIRCUIT_BREAKER_TIMEOUT` | No | `60` | Seconds the breaker stays open before testing again |
| `CIRCUIT_BREAKER_BACKOFF_MULTIPLIER` | No | `100` | Backoff multiplier for repeated openings |
| `LOG_LEVEL` | No | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `ENABLE_JSON_LOGGING` | No | `true` | Structured JSON logs |

### With or without a database

- **Without a database** (leave `DATABASE_URL` empty): trading, MCP tools and the live dashboard tabs (Open trades, Account, Prices, positions) work. The audit tabs show that the database is unavailable. See [DASHBOARD_ISSUE.md](DASHBOARD_ISSUE.md).
- **With PostgreSQL** (for example with `docker-compose up`): every request, order, trade and error is logged, and every dashboard tab works.

---

## Architecture

- **FastAPI** + **uvicorn** — async HTTP server (`server.py`)
- **oandapyV20** — OANDA REST v20 client
- **asyncpg** + **PostgreSQL** — optional audit log
- **SSE + JSON-RPC** — MCP transport for Claude Desktop

```
Client / Claude ─▶ Validator ─▶ Rate limiter ─▶ Circuit breaker ─▶ OANDA v20 API
                   (HTTP 422)   (X-RateLimit-*)  (HTTP 503 when OPEN)
                                        │
                                        └─▶ PostgreSQL audit log (optional)
```

### Resilience
- **Circuit breaker** (`circuit_breaker.py`): CLOSED → OPEN → HALF_OPEN → CLOSED, thread-safe, status shown in `/health`, `/metrics` and the dashboard
- **Rate limiting** (`rate_limiter.py`): token bucket per client and endpoint, `X-RateLimit-*` headers
- **Validation** (`validators.py`): instruments, RFC3339 dates, candle parameters, orders, trades and prices are checked before calling OANDA, with HTTP 422 and a clear message
- **Logging** (`src/logging_service.py`): structured JSON logs with correlation IDs and per-endpoint latency metrics
- **Database optimization** (`src/db_optimizer.py`): connection pooling, query caching and slow-query detection

### Project structure

```
├── server.py               FastAPI app: REST endpoints, MCP tools, dashboard route
├── dashboard.html          Web dashboard (single file)
├── circuit_breaker.py      Circuit breaker
├── rate_limiter.py         Token bucket rate limiter
├── validators.py           Input validation
├── src/                    Logging service, DB optimizer
├── tests/                  Pytest suite
├── scripts/                Dashboard demo server and screenshot script
├── docs/images/            Dashboard screenshots
├── Dockerfile, docker-compose.yml
└── *.md                    Guides and OANDA v20 reference material
```

---

## Testing

```bash
pip install -r requirements-dev.txt
pytest tests/ -v
pytest tests/ --cov=src --cov-report=term
```

The suite in `tests/` has about 390 test cases covering validators, rate limiter, circuit breaker, logging, database, documentation and every endpoint group (OANDA calls are mocked). CI runs Black, mypy, pytest with coverage and `pip-audit` on every push to `main`.

---

## Documentation

- [GETTING_STARTED.md](GETTING_STARTED.md) — Step-by-step setup
- [MCP_TOOLS_REFERENCE.md](MCP_TOOLS_REFERENCE.md) — Every tool action and its parameters
- [DASHBOARD_ISSUE.md](DASHBOARD_ISSUE.md) — Dashboard with and without a database
- [OANDA_REST_V20_Agent_Manual.md](OANDA_REST_V20_Agent_Manual.md) and [OANDA_REST_V20_Reference_Dataset.md](OANDA_REST_V20_Reference_Dataset.md) — OANDA v20 reference
- [CHANGELOG.md](CHANGELOG.md) — Release history

---

## Security

- API keys, tokens and sensitive request bodies are redacted from logs
- Input validation on every endpoint, rate limiting against abuse
- Parameterized SQL queries for the audit log
- Put a reverse proxy with HTTPS in front of the server if you expose it beyond your machine

---

## Version

- **Current version:** 4.2.0 (November 4, 2026) — see [CHANGELOG.md](CHANGELOG.md)
- **License:** GNU General Public License v3.0

This project is free software: you can redistribute it and/or modify it under the terms of the GNU General Public License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later version.

## Support

- **Issues:** [Report a bug](https://github.com/hvilleg-dev/OANDA-MCP/issues)
- **Interactive docs:** `/docs` when the server is running
- **Releases:** [GitHub Releases](https://github.com/hvilleg-dev/OANDA-MCP/releases)
