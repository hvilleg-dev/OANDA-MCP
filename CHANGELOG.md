# Changelog

All notable changes to the OANDA MCP Server will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- Contributing guide, code of conduct and security policy, in English and Spanish.
- "How it works" diagram in both READMEs.
- CI also runs the tests on Windows and macOS (Python 3.12).
- `server.json`, a Docker label and a manual "Publish image" workflow, so the server can be listed in the official MCP Registry as `io.github.hvilleg-dev/oanda-mcp` (Docker image on ghcr.io).

## [5.0.0] - 2026-12-26

Security and project-layout release. Read **Upgrading** before updating.

### Security
- **API key access control.** Set `OANDA_MCP_API_KEY` and every route except `/`, `/health`, `/dashboard` and the API docs requires `Authorization: Bearer <key>` (or `X-API-Key`). The server refuses to start without a key in live mode, in Docker or on a network address.
- **Local by default.** The server listens on `HOST=127.0.0.1`; Docker Compose publishes `127.0.0.1:8000` only.
- **No open CORS.** Cross-origin calls are off unless `CORS_ORIGINS` lists trusted origins.
- **Dashboard XSS fixed.** Every value from OANDA or the audit log is escaped; the page is served with a Content-Security-Policy and anti-framing headers.
- `/health` no longer exposes the account balance. Internal error details are no longer returned to clients.
- Docker: `.dockerignore` keeps `.env` and `.git` out of the image, the container runs as a non-root user, PostgreSQL has no published port and its password comes from `POSTGRES_PASSWORD`. No database credentials are built into the code.
- PATCH and PUT request bodies are redacted from logs like POST bodies.

### Risk controls
- New `oanda_mcp/risk.py`, applied to every new order from REST or MCP: `TRADING_ENABLED` (kill switch), `ALLOW_LIVE_TRADING` (live accounts are read-only by default), `MAX_UNITS_PER_ORDER` (default 100000), `ALLOWED_INSTRUMENTS`, `MAX_ORDERS_PER_MINUTE` (default 10). Refusals return HTTP 403 with an `errorCode`.
- Closing trades or positions, cancelling orders and changing stop losses keep working while the circuit breaker is open.

### Fixed
- Orders always carry a client order ID; after an OANDA timeout the server looks the order up instead of letting a retry open a duplicate (HTTP 504 `ORDER_STATUS_UNKNOWN` when it cannot tell).
- OANDA calls have a timeout (`REQUEST_TIMEOUT`, default 30 s).
- The circuit breaker no longer counts OANDA 4xx rejections (except 429) as failures.
- MCP tools report HTTP 4xx/5xx answers as errors (`isError: true`) instead of successes.
- Prices are sent with the precision given instead of padded to 5 decimals, which OANDA rejects for instruments such as USD_JPY.
- Position close honours partial `units` and no longer hides lookup errors as "no position".
- Order modify keeps trailing stops, client extensions and other original fields.
- The price stream stops its OANDA thread when the client disconnects and survives quiet markets; MCP sessions are capped (`MAX_MCP_SESSIONS`).
- The rate limiter keys on the real client and path instead of one shared bucket.
- The logging middleware no longer empties non-JSON responses; background log tasks are kept until they finish.
- OANDA errors map to meaningful HTTP codes (404, 429, 502 for OANDA outages); `/health` returns 503 when unhealthy.
- Query cache pattern invalidation (`QueryCache.invalidate(pattern)`) crashed; it now works.
- `/mcp` and MCP `serverInfo` report the real version.

### Changed
- **Project layout:** application code moved into the `oanda_mcp/` package; guides into `docs/`; OANDA reference material into `docs/reference/`. Start with `python -m oanda_mcp` (or `python server.py`, still supported).
- Removed the unused async circuit breaker (`src/circuit_breaker.py`) and its tests.
- Dependencies updated (FastAPI 0.168, uvicorn 0.58, requests 2.34, httpx 0.29, asyncpg 0.32); `pip-audit` reports no known vulnerabilities.
- CI: Black, mypy and pytest with coverage on Python 3.11 to 3.13, `pip-audit` on the project's own requirements, read-only token permissions, Dependabot for pip and Actions.
- `.env.example` lists exactly the variables the code reads.
- Added the GPL-3.0 `LICENSE` file.

### Upgrading from 4.x
1. Add `OANDA_MCP_API_KEY` to `.env` and send it from every client (`Authorization: Bearer <key>`). See docs/GETTING_STARTED.md for Claude Desktop.
2. For Docker Compose, add `POSTGRES_PASSWORD` to `.env`.
3. On a live account, set `ALLOW_LIVE_TRADING=true` only when you want orders to go through.
4. Imports changed: `from oanda_mcp.server import app` instead of `from server import app`.

## [4.2.0] - 2026-11-04

### Added
- **Circuit Breaker Pattern (Synchronous)** — Re-implemented as sync module
  - States: CLOSED → OPEN → HALF_OPEN → CLOSED
  - Thread-safe using threading.Lock()
  - Configurable threshold (default 5) and cooldown (default 60s)
  - Real-time metrics via `get_status()` for /health and /metrics endpoints
  - 18 unit tests covering state transitions, concurrency, recovery
- **Dashboard Circuit Breaker Panel** — Live monitoring in Overview tab
  - State indicator with color-coding (green/red/yellow)
  - Counters: consecutive fails, total failures, success rate
  - Cooldown timer and recent state change events
- **Graceful Server Shutdown** — Ctrl+C now exits cleanly
  - Signal handlers for SIGINT/SIGTERM
  - Timeouts on all async operations during shutdown
  - Explicit uvicorn.Server control for better lifecycle management

### Changed
- /health endpoint returns full circuit_breaker object instead of state string
- /health returns HTTP 503 when circuit breaker is OPEN
- /metrics now returns actual circuit breaker status from get_status()
- Improved DB connection retry logic with timeouts
- Signal handling for clean process termination

### Fixed
- Server no longer hangs on Ctrl+C during database initialization
- DB retry loops now timeout after 5s per attempt
- Graceful shutdown logs "Application shutdown complete"
- Rate limiter continues functioning alongside circuit breaker

### Testing
- 373/373 unit tests passing
- 18/18 circuit breaker specific tests
- Stress test: 200 concurrent requests → 69.5% correctly rate-limited
- Clean shutdown verified under load

## [4.1.0] - 2026-11-03

### Added
- `load_dotenv()` for improved local development support
- Comprehensive endpoint testing suite (30+ endpoints validated)

### Removed
- Circuit breaker implementation (incompatible with synchronous OANDA client)
  - Reason: circuit_breaker.call() is async but oandapyV20.API.request() is synchronous
  - Impact: Removed 35 await calls and related error handlers
  - Trade-off: Simpler codebase with direct error propagation

### Changed
- Improved OANDA API client integration with direct synchronous calls
- All 35+ REST endpoints now functioning without async/await wrapper overhead

## [4.0.0] - 2026-11-03

### Added
- **Production-grade MCP Server** for OANDA v20 trading automation
- **7 MCP Tools** with 37 total actions:
  - `account` - Account information and configuration (5 actions)
  - `instrument` - Historical candles, orderbook, positionbook (4 actions)
  - `pricing` - Real-time pricing and latest candles (3 actions)
  - `order` - Complete order management (10 actions)
  - `trade` - Trade operations: open, close, modify (7 actions)
  - `position` - Position querying and closing (4 actions)
  - `transaction` - Transaction history (4 actions)
- **Complete REST API** with 50+ endpoints across 9 categories:
  - Health checks
  - Account management
  - Instrument data
  - Real-time pricing (with SSE streaming)
  - Order management
  - Trade management
  - Position management
  - Transaction history
  - Dashboard and database logging
- **Database Audit Logging** with asyncpg + PostgreSQL
- **Interactive Documentation**:
  - Swagger UI at `/docs`
  - ReDoc at `/redoc`
  - HTML Dashboard at `/dashboard`
- **Claude Desktop Integration** via MCP protocol (SSE + JSON-RPC)
- **Docker Support** with docker-compose for local development
- **Environment Configuration** with `.env.example` template
- **Error Handling** with comprehensive V20Error catching
- **Rate Limiting** support for API call throttling
- **Retry Logic** with exponential backoff
- **CORS Support** for cross-origin requests

### Features
- ✅ Market orders with SL/TP/trailing stops
- ✅ Limit orders with expiration
- ✅ Stop orders (breakout trades)
- ✅ Market-If-Touched orders
- ✅ Order modification and cancellation
- ✅ Trade close (full/partial)
- ✅ Trade SL/TP/trailing modifications
- ✅ Position closing (long/short/both)
- ✅ Real-time price streaming
- ✅ Historical candle data (OHLCV)
- ✅ Account configuration changes
- ✅ Client extensions for custom tagging
- ✅ Request/order/trade audit logging

### Security
- ✅ API key validation
- ✅ Environment variable protection
- ✅ `.gitignore` for sensitive files
- ✅ OANDA practice/live environment support
- ✅ No hardcoded credentials

### Documentation
- ✅ Comprehensive README
- ✅ MCP Tools Reference Guide
- ✅ OANDA REST v20 Manual
- ✅ Getting Started Guide
- ✅ REST API endpoint documentation
- ✅ Environment setup instructions

### Testing
- ✅ Docker Compose test environment
- ✅ PostgreSQL integration
- ✅ Server startup validation

## Migration Guide

### From v3.x to v4.0.0
- Server now requires Python 3.10+
- `DATABASE_URL` is optional (server runs without DB)
- MCP endpoint moved to `/sse` and `/messages`
- Swagger docs now at `/docs` instead of `/swagger`

### Settings
Every setting the server reads is listed and explained in `.env.example`.

## How to Contribute

Open an issue or a pull request. The Development section of the README lists the checks CI runs (Black, mypy, pytest, pip-audit).

## Support

- Documentation: `README.md`, `docs/GETTING_STARTED.md`, `docs/MCP_TOOLS_REFERENCE.md`
- Issues: https://github.com/hvilleg-dev/OANDA-MCP/issues

## License

This project is licensed under the GNU General Public License v3.0 - see the [LICENSE](LICENSE) file for details.
