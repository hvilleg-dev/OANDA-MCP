# Test suite

412 pytest tests for the OANDA MCP Server. OANDA and PostgreSQL are always mocked, so the suite needs no account, network or database.

## Files

| File | Tests | What it covers |
|------|------:|----------------|
| `test_validators.py` | 88 | Input validation for orders, trades, instruments and IDs |
| `test_security_and_risk.py` | 39 | API key, startup checks, risk limits, duplicate-order protection, price precision, position close, MCP errors |
| `test_db_optimization.py` | 39 | PostgreSQL pool, query cache and monitoring |
| `test_logging.py` | 37 | Structured logging, redaction, metrics |
| `test_rate_limiter.py` | 34 | Per-client token bucket |
| `test_trades.py` | 20 | Trade endpoints |
| `test_orders.py` | 19 | Order endpoints |
| `test_documentation.py` | 19 | OpenAPI docs and version metadata |
| `test_circuit_breaker_sync.py` | 18 | Circuit breaker states and recovery |
| `test_database.py` | 17 | Audit log endpoints |
| `test_mcp_tools.py` | 17 | MCP tool list and calls |
| `test_account.py` | 15 | Account endpoints |
| `test_instruments.py` | 15 | Candles, order book, position book |
| `test_transactions.py` | 14 | Transaction endpoints |
| `test_health.py` | 13 | `/` and `/health` |
| `test_pricing.py` | 8 | Pricing endpoints |

`conftest.py` holds the shared fixtures: mocked OANDA client and database pool, sample OANDA responses and the test environment variables.

## Running

```bash
pip install -r requirements-dev.txt
pytest tests                                   # everything
pytest tests/test_orders.py                    # one file
pytest tests -k close_position                 # tests whose name matches
pytest tests --cov --cov-report=term-missing   # coverage of the oanda_mcp package
```

CI runs the suite on Python 3.11, 3.12 and 3.13 and fails if coverage of `oanda_mcp` drops below 60%. Each test has a 30-second timeout (`pytest.ini`).
