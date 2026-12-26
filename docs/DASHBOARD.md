# Dashboard

The server includes a web dashboard at `http://localhost:8000/dashboard`. It is a single page (`oanda_mcp/static/dashboard.html`) that reads the same REST API as any other client.

![Dashboard overview](images/dashboard-overview.png)

## Access

- If the server has `OANDA_MCP_API_KEY`, the dashboard asks for the key the first time it gets an HTTP 401. The key is kept only for the current browser tab (`sessionStorage`) and is sent as `Authorization: Bearer <key>`. The live price stream sends it as `?api_key=` because browsers cannot add headers to `EventSource`.
- The page itself is public but holds no data, and it is served with a Content-Security-Policy that only allows calls back to the same server.
- Every value that comes from OANDA or from the audit log is escaped before it is shown.

## Tabs and what they need

| Tab | Data source | Needs PostgreSQL |
|-----|-------------|:----------------:|
| Overview | `/account`, `/positions/open`, `/health`, `/db/stats`, `/db/orders`, `/db/errors` | Only the counters, latest orders and latest errors |
| Trades → Open on OANDA | `/trades/open`, `/account` | No |
| Trades → Closed (DB) | `/db/trades` | Yes |
| Orders | `/db/orders` | Yes |
| Errors | `/db/errors` | Yes |
| Requests | `/db/requests` | Yes |
| Account | `/account` | No |
| Prices | `/pricing/stream` (SSE) | No |

Without a database (`DATABASE_URL` empty) the live tabs work and the audit tabs show "HTTP 503". Start the bundled PostgreSQL with `docker compose up` to fill them.

## Screenshots

The images in `docs/images/` are generated with simulated data, never with a real account:

```bash
pip install playwright
playwright install chromium
python scripts/capture_dashboard.py
```

`scripts/dashboard_demo.py` alone serves the dashboard with fake data at `http://127.0.0.1:8765/dashboard`.
