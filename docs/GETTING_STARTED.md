# Getting Started

From zero to a running server connected to Claude, on an OANDA **practice** account.

## 1. Prerequisites

- Python 3.11 or newer, **or** Docker with Docker Compose
- An OANDA account. A free demo (practice) account is enough: <https://www.oanda.com>
- Node.js (only to connect Claude Desktop through `mcp-remote`)

## 2. OANDA credentials

1. Sign in to OANDA and open **My Account → Manage API Access**.
2. Generate a personal access token. That is your `OANDA_API_KEY`.
3. Copy your account ID (format `{siteID}-{divisionID}-{userID}-{accountNumber}`). That is your `OANDA_ACCOUNT_ID`.

Keep both private. They are only read from your `.env` file.

## 3. Get the code

```bash
git clone https://github.com/hvilleg-dev/OANDA-MCP.git
cd OANDA-MCP
```

## 4. Configure `.env`

```bash
cp .env.example .env
```

Edit `.env`:

```bash
OANDA_API_KEY=<your OANDA token>
OANDA_ACCOUNT_ID=<your account ID>
OANDA_ENVIRONMENT=practice

# Key that every client of this server must send. Generate one with:
#   python -c "import secrets; print(secrets.token_urlsafe(32))"
OANDA_MCP_API_KEY=<generated key>
```

`OANDA_MCP_API_KEY` is optional only when you run on your own machine (`HOST=127.0.0.1`) with a practice account. It is required for Docker, for any network address and for live trading. Every variable is described in [`.env.example`](../.env.example).

## 5. Start the server

**Python**

```bash
python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt
python -m oanda_mcp               # or: python server.py
```

**Docker Compose** (server + PostgreSQL audit log). Also set `POSTGRES_PASSWORD` in `.env`, then:

```bash
docker compose up -d
```

The server is published on `127.0.0.1:8000` only. The database has no published port.

## 6. Check that it works

```bash
curl http://localhost:8000/health
curl -H "Authorization: Bearer $OANDA_MCP_API_KEY" http://localhost:8000/account/summary
```

`/health` answers without a key and shows the environment, the circuit breaker and the active risk limits. Everything else needs the key once one is set.

Open the dashboard at <http://localhost:8000/dashboard> (it asks for the key) and the API docs at <http://localhost:8000/docs>.

## 7. Connect Claude Desktop

Claude Desktop starts MCP servers as local commands, so it reaches this HTTP server through [`mcp-remote`](https://www.npmjs.com/package/mcp-remote). Edit `claude_desktop_config.json`:

- macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
- Windows: `%APPDATA%\Claude\claude_desktop_config.json`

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

Restart Claude Desktop. The 7 tools (`account`, `instrument`, `pricing`, `order`, `trade`, `position`, `transaction`) appear in the tools menu. Try: *"What is my account balance and the EUR/USD price?"*

Other MCP clients that support SSE can connect to `http://localhost:8000/sse` with the same `Authorization` header.

## 8. Risk controls

Every new order passes these checks on the server before it reaches OANDA:

| Variable | Default | Effect |
|----------|---------|--------|
| `TRADING_ENABLED` | `true` | `false` blocks all new orders (kill switch) |
| `ALLOW_LIVE_TRADING` | `false` | A live account is read-only until this is `true` |
| `MAX_UNITS_PER_ORDER` | `100000` | Largest order size |
| `ALLOWED_INSTRUMENTS` | all | Comma-separated allowlist |
| `MAX_ORDERS_PER_MINUTE` | `10` | New orders per minute, all clients |

Closing trades and positions and cancelling orders are never blocked, even while the circuit breaker is open. A refused order returns HTTP 403 with an `errorCode` that names the limit.

## 9. Before using a live account

1. Run the same strategy on practice first.
2. Set `OANDA_MCP_API_KEY` (the server will not start in live mode without it).
3. Lower `MAX_UNITS_PER_ORDER` and set `ALLOWED_INSTRUMENTS` to what you actually trade.
4. Set `OANDA_ENVIRONMENT=live` and, only when you are ready, `ALLOW_LIVE_TRADING=true`.
5. Keep the server on `127.0.0.1`, or put it behind HTTPS if it must be reachable from elsewhere.

## Troubleshooting

| Symptom | Cause and fix |
|---------|---------------|
| Server exits with "OANDA_MCP_API_KEY is required" | You are on a network address, in Docker or in live mode. Set the key in `.env`. |
| HTTP 401 | The client did not send `Authorization: Bearer <key>`, or the key differs. |
| HTTP 403 with `LIVE_TRADING_DISABLED` | Live account in read-only mode. See step 9. |
| HTTP 403 with `MAX_UNITS_EXCEEDED` / `INSTRUMENT_NOT_ALLOWED` / `ORDER_RATE_EXCEEDED` | A risk limit refused the order. Adjust it in `.env` if that is intended. |
| HTTP 503 `CIRCUIT_BREAKER_OPEN` | OANDA failed several times in a row. New calls pause for `CIRCUIT_BREAKER_TIMEOUT` seconds; closing positions still works. |
| HTTP 504 `ORDER_STATUS_UNKNOWN` | OANDA did not answer in time. Check `GET /order/@<clientOrderID>` before sending the order again. |
| Audit tabs in the dashboard show HTTP 503 | No database. Set `DATABASE_URL`, or use `docker compose up`. |
| Claude Desktop does not show the tools | Check the JSON, restart Claude Desktop completely, and confirm `curl http://localhost:8000/health` works. |
