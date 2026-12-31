# OANDA MCP Server

**Model Context Protocol (MCP) server and REST API for the OANDA v20 Trading API, with a built-in web dashboard and server-side risk controls.**

[![CI](https://github.com/hvilleg-dev/OANDA-MCP/actions/workflows/ci.yml/badge.svg)](https://github.com/hvilleg-dev/OANDA-MCP/actions/workflows/ci.yml)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)
![Release](https://img.shields.io/badge/release-v5.0.0-brightgreen)
![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue)

**[Documentación en Español](./README.es.md)**

![OANDA MCP Dashboard — Overview](docs/images/dashboard-overview.png)

---

## Overview

OANDA MCP Server connects Claude (or any MCP client) and your own scripts to an OANDA account. It runs a FastAPI server that exposes:

- **7 MCP tools with 37 actions** for Claude, over SSE + JSON-RPC (`/sse`, `/messages`)
- **50+ REST endpoints** for account, market data, pricing, orders, trades, positions and transactions, documented with OpenAPI (Swagger UI and ReDoc)
- **A web dashboard** at `/dashboard` with live account data, open trades, positions, a real-time price stream, a circuit breaker panel and (with PostgreSQL) audit logs
- **Access control**: an API key for every client, and the server listens only on your machine by default
- **Risk controls** on every new order: kill switch, read-only live accounts until you opt in, maximum order size, instrument allowlist and order rate limit
- **Resilience**: circuit breaker, per-client rate limiting, input validation and duplicate-order protection
- **Optional PostgreSQL audit trail** of requests, orders, trades and errors

### How it works

```mermaid
graph LR
    C["Claude or any MCP client"] -- "SSE + JSON-RPC" --> S
    P["Your scripts"] -- "REST + API key" --> S
    D["Browser: /dashboard"] --> S
    subgraph S["OANDA MCP Server (FastAPI)"]
      A["API key and rate limit"] --> R["Risk controls"] --> B["Circuit breaker"]
    end
    B --> O["OANDA v20 API (practice or live)"]
    S -. optional .-> DB[("PostgreSQL audit log")]
```

> ⚠️ Start with `OANDA_ENVIRONMENT=practice`. A live account stays read-only until you set `ALLOW_LIVE_TRADING=true`.

---

## Agent skill (agensi.io)

A ready-made agent skill that teaches Claude and other agents to install, configure and use this server is available on agensi.io:

**[Download the OANDA MCP skill on agensi.io](https://www.agensi.io/skills/oanda-mcp)**

The skill is distributed only through agensi.io and is not part of this repository. When a change here affects how the server is installed, configured or used, the skill is updated on agensi.io as well.

---

## Quick Start

### 1. Configure

```bash
git clone https://github.com/hvilleg-dev/OANDA-MCP.git
cd OANDA-MCP
cp .env.example .env
```

Fill in `.env`:

```bash
OANDA_API_KEY=<your OANDA token>
OANDA_ACCOUNT_ID=<your account ID>
OANDA_ENVIRONMENT=practice
OANDA_MCP_API_KEY=<generate: python -c "import secrets; print(secrets.token_urlsafe(32))">
```

### 2. Run

**Python (3.11+)**

```bash
python -m venv venv
# Windows: venv\Scripts\activate
# macOS/Linux: source venv/bin/activate
pip install -r requirements.txt
python -m oanda_mcp          # or: python server.py
```

**Docker Compose (server + PostgreSQL audit log)** — also set `POSTGRES_PASSWORD` in `.env`:

```bash
docker compose up -d
```

The server is reachable at `http://localhost:8000` from your machine only.

### 3. Open

| Tool | URL | Key needed |
|------|-----|:----------:|
| **Dashboard** | http://localhost:8000/dashboard | Asked by the page |
| **Swagger UI** | http://localhost:8000/docs | No (to read) |
| **ReDoc** | http://localhost:8000/redoc | No |
| **Health** | http://localhost:8000/health | No |
| **Everything else** | REST, MCP, metrics, audit log | Yes: `Authorization: Bearer <OANDA_MCP_API_KEY>` |

Step-by-step guide: [docs/GETTING_STARTED.md](docs/GETTING_STARTED.md).

---

## Connect to Claude Desktop

Claude Desktop reaches this HTTP server through [`mcp-remote`](https://www.npmjs.com/package/mcp-remote) (needs Node.js). Add to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "oanda": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "http://localhost:8000/sse", "--header", "Authorization:${OANDA_AUTH}"],
      "env": { "OANDA_AUTH": "Bearer <your OANDA_MCP_API_KEY>" }
    }
  }
}
```

Restart Claude Desktop and the 7 OANDA tools appear. Ask, for example, *"What is my account balance and the current EUR/USD price?"*. Other MCP clients that support SSE connect to `http://localhost:8000/sse` with the same header.

---

## Security and risk controls

| Control | Setting | Default |
|---------|---------|---------|
| API key for every client | `OANDA_MCP_API_KEY` | Required for live, Docker and network addresses |
| Listen address | `HOST` | `127.0.0.1` (this machine only) |
| Browser cross-origin access | `CORS_ORIGINS` | Off |
| Kill switch for new orders | `TRADING_ENABLED` | `true` |
| Live account can place orders | `ALLOW_LIVE_TRADING` | `false` (read-only) |
| Largest order | `MAX_UNITS_PER_ORDER` | `100000` units |
| Instrument allowlist | `ALLOWED_INSTRUMENTS` | All |
| New orders per minute | `MAX_ORDERS_PER_MINUTE` | `10` |

- A refused order returns HTTP 403 with an `errorCode` that names the limit, and never reaches OANDA.
- Closing trades and positions, cancelling orders and changing stop losses are never blocked, even while the circuit breaker is open.
- Every order carries a client order ID. If OANDA times out, the server looks the order up instead of letting a retry create a duplicate.
- The dashboard escapes all data and is served with a Content-Security-Policy.

---

## Dashboard

The dashboard refreshes every 30 seconds, and the Prices tab receives a live price stream. The screenshots below were generated automatically with **simulated data**; they contain no real account data. Details: [docs/DASHBOARD.md](docs/DASHBOARD.md).

| Tab | What it shows | Needs database |
|-----|---------------|:--------------:|
| **Overview** | Account bar, audit counters, circuit breaker panel, open positions, latest orders and errors | Counters, orders and errors only |
| **Trades → Open on OANDA** | Live open trades with entry, unrealized P&L, SL, TP and trailing stop | No |
| **Trades → Closed (DB)** | Closed trades and realized P&L | Yes |
| **Orders** | Order audit log, filterable by instrument | Yes |
| **Errors** | Error log with HTTP code, message and OANDA reject reason | Yes |
| **Requests** | Every HTTP request with method, path, status and latency | Yes |
| **Account** | Full account details from OANDA | No |
| **Prices** | Real-time bid/ask stream for FX majors, metals, energy and indices | No |

| Open trades | Closed trades |
|---|---|
| ![Open trades](docs/images/dashboard-trades-open.png) | ![Closed trades](docs/images/dashboard-trades-closed.png) |

| Orders | Errors |
|---|---|
| ![Orders log](docs/images/dashboard-orders.png) | ![Errors log](docs/images/dashboard-errors.png) |

| Requests | Account |
|---|---|
| ![Requests log](docs/images/dashboard-requests.png) | ![Account details](docs/images/dashboard-account.png) |

![Real-time price stream](docs/images/dashboard-prices.png)

Regenerate the screenshots: `pip install playwright && playwright install chromium && python scripts/capture_dashboard.py`.

---

## MCP Tools

7 tools, 37 actions. Each tool takes an `action` argument. Full parameters: [docs/MCP_TOOLS_REFERENCE.md](docs/MCP_TOOLS_REFERENCE.md), or `GET /mcp/tools`.

| Tool | Actions |
|------|---------|
| `account` | `get`, `summary`, `instruments`, `changes`, `configure` |
| `instrument` | `candles`, `candles_account`, `orderbook`, `positionbook` |
| `pricing` | `get_price`, `get_prices`, `latest_candles` |
| `order` | `list`, `pending`, `get`, `place_market`, `place_limit`, `place_stop`, `place_mit`, `modify`, `cancel`, `tag` |
| `trade` | `list`, `list_open`, `get`, `close`, `modify`, `set_orders`, `tag` |
| `position` | `list_all`, `list_open`, `get`, `close` |
| `transaction` | `list`, `get`, `range`, `since` |

Tool calls that fail (including a refused order) come back with `isError: true` and the HTTP status. You can also call a tool over plain HTTP:

```bash
curl -X POST http://localhost:8000/mcp/call \
  -H "Authorization: Bearer $OANDA_MCP_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"name": "account", "arguments": {"action": "summary"}}'
```

---

## REST API Endpoints

<details>
<summary><b>Show all endpoints</b></summary>

### Health and monitoring
- `GET /` — Basic status (public)
- `GET /health` — OANDA, database, circuit breaker and risk limits (public)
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
- `GET /pricing/stream` — Real-time price stream (SSE; accepts `?api_key=`)

### Orders (new orders pass the risk controls)
- `GET /orders` — List orders
- `GET /orders/pending` — Pending orders
- `GET /order/{order_id}` — Order details (`@<clientOrderID>` also works)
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
- `POST /position/close/{instrument}` — Close position (all, or `units` of one side)

### Transactions
- `GET /transactions` — Transaction history
- `GET /transaction/{transaction_id}` — Transaction details
- `GET /transactions/range` — Transactions in an ID range
- `GET /transactions/since/{transaction_id}` — Transactions since an ID

### Audit log (requires PostgreSQL)
- `GET /db/requests`, `GET /db/orders`, `GET /db/trades`, `GET /db/errors`, `GET /db/stats`

### Dashboard and MCP
- `GET /dashboard` — Web dashboard (public page; its data calls need the key)
- `GET /mcp` — MCP server info
- `GET /mcp/tools` — Tool list with input schemas
- `POST /mcp/call` — Direct tool call
- `GET /sse` — SSE endpoint for MCP clients (accepts `?api_key=`)
- `POST /messages` — JSON-RPC endpoint for MCP clients

</details>

---

## Configuration

Copy `.env.example` to `.env`. It lists every variable the server reads, with comments. Never commit `.env`.

| Variable | Default | Description |
|----------|---------|-------------|
| `OANDA_API_KEY` | — (required) | OANDA API token |
| `OANDA_ACCOUNT_ID` | — (required) | OANDA account ID |
| `OANDA_ENVIRONMENT` | `practice` | `practice` or `live` |
| `OANDA_MCP_API_KEY` | empty | Key clients send to this server (16+ characters) |
| `HOST` / `PORT` | `127.0.0.1` / `8000` | Listen address |
| `ALLOW_UNAUTHENTICATED` | `false` | Practice only: allow a network address without a key |
| `CORS_ORIGINS` | empty | Trusted browser origins, comma-separated |
| `TRADING_ENABLED`, `ALLOW_LIVE_TRADING`, `MAX_UNITS_PER_ORDER`, `ALLOWED_INSTRUMENTS`, `MAX_ORDERS_PER_MINUTE` | see above | Risk controls |
| `REQUEST_TIMEOUT` | `30` | Seconds to wait for OANDA |
| `CIRCUIT_BREAKER_THRESHOLD` / `CIRCUIT_BREAKER_TIMEOUT` | `5` / `60` | Failures before pausing, pause in seconds |
| `DATABASE_URL` | empty | PostgreSQL for the audit log; empty = no database |
| `POSTGRES_PASSWORD` | — | Password for the Docker Compose database |
| `USE_OPTIMIZED_POOL`, `DB_POOL_MIN_SIZE`, `DB_POOL_MAX_SIZE`, `DB_CACHE_ENABLED`, `SKIP_DB_INIT` | | Database tuning |
| `LOG_LEVEL` / `ENABLE_JSON_LOGGING` | `INFO` / `true` | Logging |
| `MAX_MCP_SESSIONS` | `20` | Simultaneous MCP SSE sessions |

---

## Project structure

```
OANDA-MCP/
├── oanda_mcp/                 Application package
│   ├── server.py              FastAPI app: REST endpoints, MCP tools, dashboard route
│   ├── security.py            API key, startup checks, security headers, CORS
│   ├── risk.py                Risk controls for new orders
│   ├── circuit_breaker.py     Circuit breaker for OANDA calls
│   ├── rate_limiter.py        Per-client token bucket rate limiter
│   ├── validators.py          Input validation
│   ├── logging_service.py     Structured logging and metrics
│   ├── db_optimizer.py        PostgreSQL pool and query cache
│   └── static/dashboard.html  Web dashboard
├── server.py                  Launcher (same as python -m oanda_mcp)
├── tests/                     Pytest suite
├── scripts/                   Dashboard demo server and screenshot script
├── docs/                      Guides, dashboard screenshots, OANDA v20 reference
├── .env.example               All settings, documented
├── Dockerfile, docker-compose.yml
├── requirements.txt           Runtime dependencies
└── requirements-dev.txt       Test and quality tools
```

Where to start: **users** read [docs/GETTING_STARTED.md](docs/GETTING_STARTED.md) and `.env.example`; **developers** start in `oanda_mcp/server.py`, then `security.py` and `risk.py`.

---

## Development

```bash
pip install -r requirements-dev.txt
pytest tests                      # 412 tests, OANDA is always mocked
pytest tests --cov                # coverage of the oanda_mcp package
black --check oanda_mcp server.py tests scripts
mypy
pip-audit -r requirements.txt
```

CI runs all of these on Python 3.11, 3.12 and 3.13 for every push to `main` and every pull request, and runs the tests on Windows and macOS too. Dependabot proposes dependency updates weekly.

---

## Documentation

- [docs/GETTING_STARTED.md](docs/GETTING_STARTED.md) — Step-by-step setup, Claude Desktop, live-account checklist, troubleshooting
- [docs/MCP_TOOLS_REFERENCE.md](docs/MCP_TOOLS_REFERENCE.md) — Every tool action and its parameters
- [docs/DASHBOARD.md](docs/DASHBOARD.md) — Dashboard tabs, access and screenshots
- [docs/reference/](docs/reference/) — OANDA v20 API reference material
- [CHANGELOG.md](CHANGELOG.md) — Release history and upgrade notes

---

## Contributing

Contributions are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md), the [code of conduct](CODE_OF_CONDUCT.md) and the [security policy](SECURITY.md) first. Never share real OANDA credentials in issues or pull requests.

---

## License

GNU General Public License v3.0 — see [LICENSE](LICENSE).

Trading involves risk. This software does not guarantee results; test on a practice account first.

## Support

- **Issues:** [Report a bug](https://github.com/hvilleg-dev/OANDA-MCP/issues)
- **Agent skill:** [agensi.io/skills/oanda-mcp](https://www.agensi.io/skills/oanda-mcp)
