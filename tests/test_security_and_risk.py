"""Tests for API key access control, risk limits and order safety."""

import importlib
import sys
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from oanda_mcp.circuit_breaker import CircuitBreaker, CircuitBreakerOpenError
from oanda_mcp.risk import RiskLimitError, RiskPolicy
from oanda_mcp.security import ConfigurationError, check_startup, is_loopback

API_KEY = "test-api-key-0123456789"

ORDER_FILLED = {
    "orderCreateTransaction": {"id": "100"},
    "orderFillTransaction": {"id": "101", "tradeOpened": {"tradeID": "200"}},
}


def load_server(extra_env=None):
    """Import a fresh server module with a mocked OANDA client."""
    env = {
        "OANDA_API_KEY": "test-key",
        "OANDA_ACCOUNT_ID": "123456",
        "OANDA_ENVIRONMENT": "practice",
        "SKIP_DB_INIT": "true",
        "DATABASE_URL": "",
    }
    env.update(extra_env or {})
    env_patch = patch.dict("os.environ", env)
    env_patch.start()
    api_patch = patch("oandapyV20.API")
    api_cls = api_patch.start()
    client = MagicMock()
    api_cls.return_value = client
    sys.modules.pop("oanda_mcp.server", None)
    server = importlib.import_module("oanda_mcp.server")
    return server, client, [api_patch, env_patch]


@pytest.fixture
def make_server():
    patches = []

    def _make(extra_env=None):
        server, client, p = load_server(extra_env)
        patches.extend(p)
        return server, client

    yield _make
    for p in patches:
        p.stop()
    sys.modules.pop("oanda_mcp.server", None)


def respond_with(client, body):
    def _request(endpoint):
        endpoint.response = body
        return body

    client.request.side_effect = _request


# ── Startup checks ─────────────────────────────────────────────────────────


class TestStartupChecks:
    def test_loopback_hosts(self):
        assert is_loopback("127.0.0.1")
        assert is_loopback("localhost")
        assert is_loopback("::1")
        assert not is_loopback("0.0.0.0")
        assert not is_loopback("192.168.1.10")

    def test_local_practice_without_key_is_allowed(self):
        check_startup("127.0.0.1", "practice", None)

    def test_network_bind_without_key_is_refused(self, monkeypatch):
        monkeypatch.delenv("ALLOW_UNAUTHENTICATED", raising=False)
        with pytest.raises(ConfigurationError):
            check_startup("0.0.0.0", "practice", None)

    def test_network_bind_practice_explicit_opt_out(self, monkeypatch):
        monkeypatch.setenv("ALLOW_UNAUTHENTICATED", "true")
        check_startup("0.0.0.0", "practice", None)

    def test_live_without_key_is_refused_even_locally(self, monkeypatch):
        monkeypatch.setenv("ALLOW_UNAUTHENTICATED", "true")
        with pytest.raises(ConfigurationError):
            check_startup("127.0.0.1", "live", None)

    def test_short_key_is_refused(self):
        with pytest.raises(ConfigurationError):
            check_startup("127.0.0.1", "practice", "short")


# ── API key middleware ─────────────────────────────────────────────────────


class TestApiKey:
    def test_requests_without_key_are_rejected(self, make_server):
        server, client = make_server({"OANDA_MCP_API_KEY": API_KEY})
        respond_with(client, {"account": {"id": "123456"}})
        api = TestClient(server.app)
        assert api.get("/account").status_code == 401
        assert (
            api.post(
                "/order/market", json={"instrument": "EUR_USD", "units": 10}
            ).status_code
            == 401
        )
        assert (
            api.post(
                "/mcp/call", json={"name": "account", "arguments": {"action": "get"}}
            ).status_code
            == 401
        )

    def test_wrong_key_is_rejected(self, make_server):
        server, client = make_server({"OANDA_MCP_API_KEY": API_KEY})
        api = TestClient(server.app)
        assert (
            api.get("/account", headers={"Authorization": "Bearer nope"}).status_code
            == 401
        )

    def test_bearer_and_header_keys_are_accepted(self, make_server):
        server, client = make_server({"OANDA_MCP_API_KEY": API_KEY})
        respond_with(client, {"account": {"id": "123456"}})
        api = TestClient(server.app)
        assert (
            api.get(
                "/account", headers={"Authorization": f"Bearer {API_KEY}"}
            ).status_code
            == 200
        )
        assert api.get("/account", headers={"X-API-Key": API_KEY}).status_code == 200

    def test_query_key_only_for_streams(self, make_server):
        server, client = make_server({"OANDA_MCP_API_KEY": API_KEY})
        respond_with(client, {"account": {"id": "123456"}})
        api = TestClient(server.app)
        assert api.get(f"/account?api_key={API_KEY}").status_code == 401

    def test_public_paths_need_no_key(self, make_server):
        server, client = make_server({"OANDA_MCP_API_KEY": API_KEY})
        respond_with(
            client, {"account": {"id": "123456", "currency": "USD", "balance": "1"}}
        )
        api = TestClient(server.app)
        assert api.get("/").status_code == 200
        assert api.get("/health").status_code == 200
        assert api.get("/dashboard").status_code == 200

    def test_health_does_not_expose_balance(self, make_server):
        server, client = make_server()
        respond_with(
            client, {"account": {"id": "123456", "currency": "USD", "balance": "99999"}}
        )
        body = TestClient(server.app).get("/health").json()
        assert "balance" not in body
        assert body["risk"]["max_units_per_order"] == 100000

    def test_dashboard_has_security_headers(self, make_server):
        server, _ = make_server()
        resp = TestClient(server.app).get("/dashboard")
        assert "default-src 'self'" in resp.headers["content-security-policy"]
        assert resp.headers["x-frame-options"] == "DENY"

    def test_no_wildcard_cors(self, make_server):
        server, _ = make_server()
        resp = TestClient(server.app).get(
            "/",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert resp.headers.get("access-control-allow-origin") is None


# ── Risk policy ────────────────────────────────────────────────────────────


class TestRiskPolicy:
    def test_defaults(self):
        policy = RiskPolicy(environment="practice")
        policy.check_new_order("EUR_USD", 1000)

    def test_kill_switch(self):
        with pytest.raises(RiskLimitError) as exc:
            RiskPolicy(trading_enabled=False).check_new_order("EUR_USD", 1)
        assert exc.value.code == "TRADING_DISABLED"

    def test_live_is_read_only_by_default(self):
        with pytest.raises(RiskLimitError) as exc:
            RiskPolicy(environment="live").check_new_order("EUR_USD", 1)
        assert exc.value.code == "LIVE_TRADING_DISABLED"

    def test_live_opt_in(self):
        RiskPolicy(environment="live", allow_live_trading=True).check_new_order(
            "EUR_USD", 1
        )

    def test_max_units(self):
        with pytest.raises(RiskLimitError) as exc:
            RiskPolicy(max_units_per_order=500).check_new_order("EUR_USD", -501)
        assert exc.value.code == "MAX_UNITS_EXCEEDED"

    def test_allowlist(self):
        policy = RiskPolicy(allowed_instruments=frozenset({"EUR_USD"}))
        policy.check_new_order("eur_usd", 1)
        with pytest.raises(RiskLimitError) as exc:
            policy.check_new_order("XAU_USD", 1)
        assert exc.value.code == "INSTRUMENT_NOT_ALLOWED"

    def test_order_rate(self):
        policy = RiskPolicy(max_orders_per_minute=2)
        policy.check_new_order("EUR_USD", 1)
        policy.check_new_order("EUR_USD", 1)
        with pytest.raises(RiskLimitError) as exc:
            policy.check_new_order("EUR_USD", 1)
        assert exc.value.code == "ORDER_RATE_EXCEEDED"

    def test_from_env(self, monkeypatch):
        monkeypatch.setenv("MAX_UNITS_PER_ORDER", "250")
        monkeypatch.setenv("ALLOWED_INSTRUMENTS", "EUR_USD, xau_usd")
        monkeypatch.setenv("TRADING_ENABLED", "false")
        policy = RiskPolicy.from_env("practice")
        assert policy.max_units_per_order == 250
        assert policy.allowed_instruments == frozenset({"EUR_USD", "XAU_USD"})
        assert policy.trading_enabled is False

    def test_invalid_env_value(self, monkeypatch):
        monkeypatch.setenv("MAX_UNITS_PER_ORDER", "lots")
        with pytest.raises(ValueError):
            RiskPolicy.from_env("practice")


class TestRiskOnEndpoints:
    def test_order_over_limit_is_refused_before_oanda(self, make_server):
        server, client = make_server({"MAX_UNITS_PER_ORDER": "1000"})
        respond_with(client, ORDER_FILLED)
        resp = TestClient(server.app).post(
            "/order/market", json={"instrument": "EUR_USD", "units": 5000}
        )
        assert resp.status_code == 403
        assert resp.json()["detail"]["errorCode"] == "MAX_UNITS_EXCEEDED"
        client.request.assert_not_called()

    def test_live_orders_blocked_without_opt_in(self, make_server):
        server, client = make_server(
            {"OANDA_ENVIRONMENT": "live", "OANDA_MCP_API_KEY": API_KEY}
        )
        respond_with(client, ORDER_FILLED)
        resp = TestClient(server.app).post(
            "/order/market",
            json={"instrument": "EUR_USD", "units": 10},
            headers={"Authorization": f"Bearer {API_KEY}"},
        )
        assert resp.status_code == 403
        assert resp.json()["detail"]["errorCode"] == "LIVE_TRADING_DISABLED"
        client.request.assert_not_called()

    def test_kill_switch_still_allows_closing(self, make_server):
        server, client = make_server({"TRADING_ENABLED": "false"})
        respond_with(client, {"orderFillTransaction": {"id": "9"}})
        api = TestClient(server.app)
        assert (
            api.post(
                "/order/market", json={"instrument": "EUR_USD", "units": 10}
            ).status_code
            == 403
        )
        assert api.put("/trade/200/close", json={}).status_code == 200

    def test_orders_get_a_client_id(self, make_server):
        server, client = make_server()
        respond_with(client, ORDER_FILLED)
        resp = TestClient(server.app).post(
            "/order/market", json={"instrument": "EUR_USD", "units": 10}
        )
        assert resp.status_code in (200, 201)
        sent = client.request.call_args[0][0].data["order"]
        assert sent["clientExtensions"]["id"].startswith("mcp-")

    def test_timeout_finds_existing_order_instead_of_duplicating(self, make_server):
        import requests

        server, client = make_server()
        calls = []

        def _request(endpoint):
            calls.append(type(endpoint).__name__)
            if type(endpoint).__name__ == "OrderCreate":
                raise requests.exceptions.Timeout("slow")
            endpoint.response = {"order": {"id": "100", "state": "FILLED"}}
            return endpoint.response

        client.request.side_effect = _request
        resp = TestClient(server.app).post(
            "/order/market",
            json={"instrument": "EUR_USD", "units": 10, "client_id": "abc"},
        )
        assert resp.status_code in (200, 201)
        assert resp.json()["clientOrderID"] == "abc"
        assert calls == ["OrderCreate", "OrderDetails"]

    def test_timeout_without_order_reports_unknown_status(self, make_server):
        import requests

        server, client = make_server()
        client.request.side_effect = requests.exceptions.Timeout("slow")
        resp = TestClient(server.app).post(
            "/order/market", json={"instrument": "EUR_USD", "units": 10}
        )
        assert resp.status_code == 504
        assert resp.json()["detail"]["errorCode"] == "ORDER_STATUS_UNKNOWN"

    def test_prices_are_not_padded(self, make_server):
        server, client = make_server()
        respond_with(client, ORDER_FILLED)
        TestClient(server.app).post(
            "/order/market",
            json={"instrument": "USD_JPY", "units": 10, "stop_loss": 158.3},
        )
        sent = client.request.call_args[0][0].data["order"]
        assert sent["stopLossOnFill"]["price"] == "158.3"


# ── Position close ────────────────────────────────────────────────────────


class TestPositionClose:
    def _server(self, make_server, long_units="100", short_units="0"):
        server, client = make_server()
        sent = []

        def _request(endpoint):
            name = type(endpoint).__name__
            if name == "PositionDetails":
                endpoint.response = {
                    "position": {
                        "long": {"units": long_units},
                        "short": {"units": short_units},
                    }
                }
            else:
                sent.append(endpoint.data)
                endpoint.response = {"longOrderFillTransaction": {"id": "1"}}
            return endpoint.response

        client.request.side_effect = _request
        return TestClient(server.app), sent

    def test_partial_close_sends_units(self, make_server):
        api, sent = self._server(make_server)
        resp = api.post("/position/close/EUR_USD", json={"units": "40", "side": "long"})
        assert resp.status_code == 200
        assert sent == [{"longUnits": "40"}]

    def test_full_close(self, make_server):
        api, sent = self._server(make_server)
        assert api.post("/position/close/EUR_USD", json={}).status_code == 200
        assert sent == [{"longUnits": "ALL"}]

    def test_no_position_is_a_client_error(self, make_server):
        api, sent = self._server(make_server, long_units="0")
        assert api.post("/position/close/EUR_USD", json={}).status_code == 400
        assert sent == []

    def test_invalid_units(self, make_server):
        api, _ = self._server(make_server)
        assert (
            api.post("/position/close/EUR_USD", json={"units": "-5"}).status_code == 422
        )


# ── Circuit breaker ───────────────────────────────────────────────────────


class FakeV20Error(Exception):
    def __init__(self, code):
        super().__init__(f"HTTP {code}")
        self.code = code


class TestCircuitBreakerClientErrors:
    def test_client_errors_do_not_open_the_breaker(self):
        cb = CircuitBreaker(threshold=2, cooldown=60)

        def reject():
            raise FakeV20Error(400)

        for _ in range(5):
            with pytest.raises(FakeV20Error):
                cb.call(reject)
        assert cb.get_status()["state"] == "CLOSED"

    def test_server_errors_open_the_breaker(self):
        cb = CircuitBreaker(threshold=2, cooldown=60)

        def fail():
            raise FakeV20Error(503)

        for _ in range(2):
            with pytest.raises(FakeV20Error):
                cb.call(fail)
        assert cb.get_status()["state"] == "OPEN"
        with pytest.raises(CircuitBreakerOpenError):
            cb.call(lambda: "blocked")

    def test_call_always_runs_while_open(self):
        cb = CircuitBreaker(threshold=1, cooldown=60)
        with pytest.raises(FakeV20Error):
            cb.call(lambda: (_ for _ in ()).throw(FakeV20Error(500)))
        assert cb.get_status()["state"] == "OPEN"
        assert cb.call_always(lambda: "closed the trade") == "closed the trade"


# ── MCP errors ────────────────────────────────────────────────────────────


class TestMcpErrors:
    def test_http_errors_are_reported_as_errors(self, make_server):
        server, _ = make_server()

        class Resp:
            status_code = 403
            text = ""

            def json(self):
                return {"detail": {"errorCode": "MAX_UNITS_EXCEEDED"}}

        with pytest.raises(server.ToolError) as exc:
            server._tool_result(Resp())
        assert exc.value.status_code == 403

    def test_success_passes_through(self, make_server):
        server, _ = make_server()

        class Resp:
            status_code = 200
            text = ""

            def json(self):
                return {"ok": True}

        assert server._tool_result(Resp()) == {"ok": True}
