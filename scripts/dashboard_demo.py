#!/usr/bin/env python3
"""Demo server for the OANDA MCP dashboard (simulated data only).

Serves ``dashboard.html`` together with fake JSON for every endpoint the
dashboard calls, so the dashboard can be opened, shown and screenshotted
without OANDA credentials, without a database and without touching any
OANDA account. Nothing here talks to OANDA.

Usage::

    python scripts/dashboard_demo.py            # http://127.0.0.1:8765/dashboard
    python scripts/dashboard_demo.py --port 9000

Only the Python standard library is used.
"""

from __future__ import annotations

import argparse
import json
import random
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
DASHBOARD = ROOT / "oanda_mcp" / "static" / "dashboard.html"

NOW = datetime(2026, 12, 26, 15, 30, tzinfo=timezone.utc)
START = time.time()


def ts(minutes_ago: float) -> str:
    return (NOW - timedelta(minutes=minutes_ago)).isoformat().replace("+00:00", "Z")


# Base prices used for the simulated stream (demo values, not market data).
BASE_PRICES = {
    "EUR_USD": 1.04215,
    "GBP_USD": 1.25480,
    "USD_JPY": 157.312,
    "AUD_USD": 0.62145,
    "USD_CAD": 1.43720,
    "USD_CHF": 0.90155,
    "NZD_USD": 0.56310,
    "XAU_USD": 2634.45,
    "XAG_USD": 29.618,
    "XPT_USD": 942.30,
    "WTICO_USD": 69.84,
    "BCO_USD": 73.12,
    "NATGAS_USD": 3.912,
    "US30_USD": 43120.5,
    "SPX500_USD": 5974.2,
    "NAS100_USD": 21510.8,
    "DE30_EUR": 19985.4,
}

ACCOUNT = {
    "id": "101-000-0000000-001",
    "alias": "Demo practice account",
    "currency": "USD",
    "balance": "100000.0000",
    "NAV": "100412.3800",
    "unrealizedPL": "412.3800",
    "pl": "2875.4100",
    "marginUsed": "3150.2200",
    "marginAvailable": "97262.1600",
    "marginRate": "0.02",
    "openTradeCount": 3,
    "openPositionCount": 3,
    "pendingOrderCount": 2,
    "hedgingEnabled": False,
}

TRADES = [
    {
        "id": "4821",
        "instrument": "EUR_USD",
        "currentUnits": "10000",
        "price": "1.03980",
        "unrealizedPL": "235.0000",
        "openTime": ts(185),
        "stopLossOrder": {"price": "1.03500"},
        "takeProfitOrder": {"price": "1.04800"},
    },
    {
        "id": "4835",
        "instrument": "XAU_USD",
        "currentUnits": "5",
        "price": "2618.20",
        "unrealizedPL": "81.2500",
        "openTime": ts(96),
        "stopLossOrder": {"price": "2595.00"},
        "trailingStopLossOrder": {"distance": "12.00"},
    },
    {
        "id": "4842",
        "instrument": "USD_JPY",
        "currentUnits": "-8000",
        "price": "157.520",
        "unrealizedPL": "96.1300",
        "openTime": ts(42),
        "stopLossOrder": {"price": "158.300"},
        "takeProfitOrder": {"price": "156.200"},
    },
]

POSITIONS = [
    {
        "instrument": "EUR_USD",
        "pl": "1210.4400",
        "unrealizedPL": "235.0000",
        "long": {"units": "10000", "averagePrice": "1.03980"},
        "short": {"units": "0"},
    },
    {
        "instrument": "XAU_USD",
        "pl": "980.1200",
        "unrealizedPL": "81.2500",
        "long": {"units": "5", "averagePrice": "2618.20"},
        "short": {"units": "0"},
    },
    {
        "instrument": "USD_JPY",
        "pl": "684.8500",
        "unrealizedPL": "96.1300",
        "long": {"units": "0"},
        "short": {"units": "-8000", "averagePrice": "157.520"},
    },
]

ORDERS_LOG = [
    {
        "created_at": ts(42),
        "order_type": "MARKET",
        "instrument": "USD_JPY",
        "units": "-8000",
        "price": "157.520",
        "stop_loss": "158.300",
        "take_profit": "156.200",
        "status": "FILLED",
        "oanda_trade_id": "4842",
    },
    {
        "created_at": ts(60),
        "order_type": "LIMIT",
        "instrument": "GBP_USD",
        "units": "6000",
        "price": "1.24900",
        "stop_loss": "1.24300",
        "take_profit": "1.26200",
        "status": "CREATED",
    },
    {
        "created_at": ts(96),
        "order_type": "MARKET",
        "instrument": "XAU_USD",
        "units": "5",
        "price": "2618.20",
        "stop_loss": "2595.00",
        "status": "FILLED",
        "oanda_trade_id": "4835",
    },
    {
        "created_at": ts(130),
        "order_type": "STOP",
        "instrument": "AUD_USD",
        "units": "-5000",
        "price": "0.61800",
        "status": "CANCELLED",
    },
    {
        "created_at": ts(158),
        "order_type": "MARKET",
        "instrument": "NAS100_USD",
        "units": "2",
        "status": "REJECTED",
    },
    {
        "created_at": ts(185),
        "order_type": "MARKET",
        "instrument": "EUR_USD",
        "units": "10000",
        "price": "1.03980",
        "stop_loss": "1.03500",
        "take_profit": "1.04800",
        "status": "FILLED",
        "oanda_trade_id": "4821",
    },
    {
        "created_at": ts(240),
        "order_type": "LIMIT",
        "instrument": "USD_CAD",
        "units": "-4000",
        "price": "1.44100",
        "status": "CREATED",
    },
    {
        "created_at": ts(300),
        "order_type": "MARKET",
        "instrument": "XAG_USD",
        "units": "150",
        "price": "29.410",
        "status": "FILLED",
        "oanda_trade_id": "4790",
    },
]
for _o in ORDERS_LOG:
    _o["raw_response"] = {
        "demo": True,
        "orderType": _o["order_type"],
        "status": _o["status"],
    }

TRADES_LOG = [
    {
        "created_at": ts(70),
        "trade_id": "4790",
        "instrument": "XAG_USD",
        "action": "CLOSE",
        "units": "150",
        "price": "29.702",
        "realized_pl": "43.80",
    },
    {
        "created_at": ts(210),
        "trade_id": "4766",
        "instrument": "GBP_USD",
        "action": "CLOSE",
        "units": "-7000",
        "price": "1.25120",
        "realized_pl": "126.00",
    },
    {
        "created_at": ts(420),
        "trade_id": "4731",
        "instrument": "SPX500_USD",
        "action": "CLOSE",
        "units": "3",
        "price": "5948.10",
        "realized_pl": "-38.40",
    },
    {
        "created_at": ts(610),
        "trade_id": "4712",
        "instrument": "EUR_USD",
        "action": "CLOSE",
        "units": "12000",
        "price": "1.04090",
        "realized_pl": "214.80",
    },
    {
        "created_at": ts(900),
        "trade_id": "4688",
        "instrument": "WTICO_USD",
        "action": "CLOSE",
        "units": "-200",
        "price": "70.42",
        "realized_pl": "-56.00",
    },
]
for _t in TRADES_LOG:
    _t["raw_response"] = {"demo": True, "tradeID": _t["trade_id"]}

ERRORS_LOG = [
    {
        "created_at": ts(158),
        "method": "POST",
        "path": "/order/market",
        "error_code": "422",
        "error_message": "Insufficient margin for requested units",
        "reject_reason": "INSUFFICIENT_MARGIN",
    },
    {
        "created_at": ts(380),
        "method": "GET",
        "path": "/instruments/XYZ_USD/candles",
        "error_code": "422",
        "error_message": "Invalid instrument format",
        "reject_reason": None,
    },
    {
        "created_at": ts(720),
        "method": "POST",
        "path": "/order/limit",
        "error_code": "429",
        "error_message": "Rate limit exceeded, retry after 12s",
        "reject_reason": None,
    },
]
for _e in ERRORS_LOG:
    _e["raw_response"] = {"demo": True, "errorMessage": _e["error_message"]}

_REQ_PATHS = [
    ("GET", "/account", 200, 84),
    ("GET", "/trades/open", 200, 71),
    ("GET", "/positions/open", 200, 66),
    ("POST", "/mcp/call", 200, 132),
    ("GET", "/pricing", 200, 58),
    ("POST", "/order/market", 201, 214),
    ("GET", "/instruments/EUR_USD/candles", 200, 143),
    ("POST", "/order/market", 422, 12),
    ("PATCH", "/trade/4821", 200, 188),
    ("GET", "/health", 200, 77),
    ("DELETE", "/order/4799", 200, 95),
    ("GET", "/instruments/XYZ_USD/candles", 422, 4),
    ("PUT", "/trade/4790/close", 200, 201),
    ("GET", "/transactions", 200, 119),
    ("POST", "/order/limit", 429, 2),
]
REQUESTS_LOG = []
for _i, (_m, _p, _s, _d) in enumerate(_REQ_PATHS):
    REQUESTS_LOG.append(
        {
            "created_at": ts(5 + _i * 23),
            "method": _m,
            "path": _p,
            "status_code": _s,
            "duration_ms": _d,
            "error_code": str(_s) if _s >= 400 else None,
            "response_body": {"demo": True, "status": _s},
        }
    )

DB_STATS = {
    "total_requests": 1284,
    "total_errors": 17,
    "total_orders": 96,
    "filled_orders": 81,
    "rejected_orders": 4,
    "total_trades": 63,
}


def health() -> dict:
    return {
        "status": "healthy",
        "oanda_connection": "ok",
        "db_connection": "ok",
        "environment": "practice",
        "mode": "PRACTICE",
        "currency": "USD",
        "balance": ACCOUNT["balance"],
        "circuit_breaker": {
            "state": "CLOSED",
            "failures": 0,
            "total_failures": 3,
            "total_calls": 1284,
            "total_success": 1281,
            "cooldown_remaining_s": 0,
            "uptime_s": 3 * 3600 + 25 * 60 + (time.time() - START),
            "recent_events": [
                {
                    "ts": NOW.timestamp() - 7200,
                    "from": "CLOSED",
                    "to": "OPEN",
                    "failures": 5,
                },
                {
                    "ts": NOW.timestamp() - 7140,
                    "from": "OPEN",
                    "to": "HALF_OPEN",
                    "failures": 5,
                },
                {
                    "ts": NOW.timestamp() - 7138,
                    "from": "HALF_OPEN",
                    "to": "CLOSED",
                    "failures": 0,
                },
            ],
        },
    }


def limited(rows: list, query: dict) -> list:
    try:
        limit = int(query.get("limit", ["50"])[0])
    except ValueError:
        limit = 50
    return rows[:limit]


class Handler(BaseHTTPRequestHandler):
    server_version = "OandaMcpDashboardDemo/1.0"

    def log_message(self, fmt: str, *args: object) -> None:  # quiet
        pass

    def _json(self, data: object, status: int = 200) -> None:
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _stream(self, query: dict) -> None:
        ids = query.get("instruments", [",".join(BASE_PRICES)])[0].split(",")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        rnd = random.Random(42)
        prices = {i: BASE_PRICES.get(i, 1.0) for i in ids}
        try:
            for step in range(2000):
                for inst in ids:
                    p = prices[inst] * (1 + rnd.uniform(-0.0007, 0.0007))
                    prices[inst] = p
                    spread = p * 0.00008
                    tick = {
                        "type": "PRICE",
                        "instrument": inst,
                        "time": datetime.now(timezone.utc).isoformat(),
                        "bids": [{"price": f"{p:.5f}"}],
                        "asks": [{"price": f"{p + spread:.5f}"}],
                    }
                    self.wfile.write(f"data: {json.dumps(tick)}\n\n".encode())
                self.wfile.flush()
                time.sleep(0.25)
        except (BrokenPipeError, ConnectionResetError):
            return

    def do_GET(self) -> None:  # noqa: N802
        url = urlparse(self.path)
        q = parse_qs(url.query)
        path = url.path
        if path in ("/", "/dashboard"):
            body = DASHBOARD.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        routes = {
            "/health": health,
            "/account": lambda: {"account": ACCOUNT},
            "/trades/open": lambda: {"trades": TRADES},
            "/positions/open": lambda: {"positions": POSITIONS},
            "/db/stats": lambda: DB_STATS,
            "/db/orders": lambda: limited(
                [
                    o
                    for o in ORDERS_LOG
                    if not q.get("instrument") or o["instrument"] == q["instrument"][0]
                ],
                q,
            ),
            "/db/trades": lambda: limited(TRADES_LOG, q),
            "/db/errors": lambda: limited(ERRORS_LOG, q),
            "/db/requests": lambda: limited(
                [
                    r
                    for r in REQUESTS_LOG
                    if q.get("only_errors", ["false"])[0] != "true"
                    or r["status_code"] >= 400
                ],
                q,
            ),
        }
        if path == "/pricing/stream":
            self._stream(q)
        elif path in routes:
            self._json(routes[path]())
        else:
            self._json({"detail": "Not found in demo server"}, 404)


def serve(port: int) -> ThreadingHTTPServer:
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    serve(args.port)
    print(
        f"Demo dashboard (simulated data): http://127.0.0.1:{args.port}/dashboard  (Ctrl+C to stop)"
    )
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
