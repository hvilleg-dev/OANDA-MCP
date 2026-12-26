import os
import json
import time
import uuid
import asyncio
import asyncpg
from typing import Dict, Any, Optional
from datetime import datetime, timezone
from contextlib import asynccontextmanager
from dotenv import load_dotenv

load_dotenv()

from fastapi import FastAPI, HTTPException, Request, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse, Response
from pydantic import BaseModel, Field
from oandapyV20 import API
from oandapyV20.endpoints import (
    accounts,
    orders,
    positions,
    pricing,
    instruments,
    trades,
    transactions,
)
from oandapyV20.exceptions import V20Error
import requests
import uvicorn
import logging

# Database optimization imports
from .db_optimizer import OptimizedConnectionPool, create_optimized_pool

# Enhanced logging imports
from .logging_service import LoggingService, LoggingConfig

from .rate_limiter import current_request, rate_limit
from .circuit_breaker import CircuitBreaker, CircuitBreakerOpenError
from . import __version__
from .risk import RiskLimitError, RiskPolicy
from .security import (
    APIKeyMiddleware,
    ConfigurationError,
    SecurityHeadersMiddleware,
    check_startup,
    cors_origins,
    get_api_key,
)
from .validators import (
    validate_candle_params,
    validate_order_params,
    validate_trade_params,
    validate_instrument_name,
    validate_rfc3339_datetime,
    validate_price_range,
    validate_price_component,
    validate_time_in_force,
)

# ──────────────────────────────────────────────
# Logging - Initialize Enhanced Logging Service
# ──────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s"
)
logger = logging.getLogger(__name__)

# Initialize enhanced logging service (without DB yet, will update in lifespan)
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
ENABLE_JSON_LOGGING = os.getenv("ENABLE_JSON_LOGGING", "true").lower() == "true"
logging_config = LoggingConfig(
    log_level=LOG_LEVEL,
    enable_json=ENABLE_JSON_LOGGING,
    enable_console=True,
    enable_file=True,
    log_dir="logs",
)
logging_service = LoggingService(config=logging_config)


# ──────────────────────────────────────────────
# Validation Error Handler
# ──────────────────────────────────────────────
def handle_validation_error(
    error_msg: str, field: Optional[str] = None, value: Optional[str] = None
) -> HTTPException:
    """
    Creates an HTTP 422 response for validation errors.

    Args:
        error_msg: The validation error message
        field: The field that failed validation (optional)
        value: The invalid value (optional)

    Returns:
        HTTPException with 422 status code and detailed error info
    """
    detail: Dict[str, Any] = {
        "errorCode": "INVALID_PARAMETER",
        "errorMessage": error_msg,
    }

    if field or value:
        detail["details"] = {}
        if field:
            detail["details"]["field"] = field
        if value is not None:
            detail["details"]["value"] = value

    return HTTPException(status_code=422, detail=detail)


# ──────────────────────────────────────────────
# Pydantic Models
# ──────────────────────────────────────────────


class MarketOrderRequest(BaseModel):
    """Market order request. Places an order at current market price."""

    instrument: str = Field(
        ...,
        examples=["EUR_USD"],
        description="Instrument/currency pair (e.g., EUR_USD, GBP_USD, XAU_USD)",
    )
    units: int = Field(
        ..., examples=[1000], description="Order size. Positive=buy, negative=sell"
    )
    stop_loss: Optional[float] = Field(
        None, examples=[1.07000], description="Stop loss price (optional)"
    )
    take_profit: Optional[float] = Field(
        None, examples=[1.10000], description="Take profit price (optional)"
    )
    trailing_stop: Optional[float] = Field(
        None, examples=[0.0050], description="Trailing stop distance in pips (optional)"
    )
    time_in_force: Optional[str] = Field(
        "FOK",
        examples=["FOK"],
        description="FOK (fill-or-kill) or IOC (immediate-or-cancel)",
    )
    client_id: Optional[str] = Field(
        None,
        examples=["my-order-001"],
        description="Custom order ID for client-side tracking",
    )


class LimitOrderRequest(BaseModel):
    """Limit order request. Executes when price reaches specified level."""

    instrument: str = Field(
        ..., examples=["EUR_USD"], description="Instrument/currency pair"
    )
    units: int = Field(
        ..., examples=[1000], description="Order size. Positive=buy, negative=sell"
    )
    price: float = Field(
        ..., examples=[1.07500], description="Limit price at which order executes"
    )
    stop_loss: Optional[float] = Field(
        None, examples=[1.07000], description="Stop loss price (optional)"
    )
    take_profit: Optional[float] = Field(
        None, examples=[1.10000], description="Take profit price (optional)"
    )
    trailing_stop: Optional[float] = Field(
        None, examples=[0.0050], description="Trailing stop distance (optional)"
    )
    expiry: Optional[str] = Field(
        None,
        examples=["2024-12-31T23:59:59Z"],
        description="Order expiry RFC3339. Omit for GTC",
    )
    client_id: Optional[str] = Field(
        None, examples=["my-limit-001"], description="Custom order ID"
    )


class StopOrderRequest(BaseModel):
    """Stop order request. Activates when price exceeds specified level."""

    instrument: str = Field(
        ..., examples=["EUR_USD"], description="Instrument/currency pair"
    )
    units: int = Field(
        ..., examples=[1000], description="Order size. Positive=buy, negative=sell"
    )
    price: float = Field(..., examples=[1.09000], description="Stop activation price")
    stop_loss: Optional[float] = Field(
        None, examples=[1.08500], description="Stop loss price (optional)"
    )
    take_profit: Optional[float] = Field(
        None, examples=[1.11000], description="Take profit price (optional)"
    )
    expiry: Optional[str] = Field(
        None, examples=["2024-12-31T23:59:59Z"], description="Order expiry RFC3339"
    )


class ModifyOrderRequest(BaseModel):
    """Modify order request. Updates parameters of pending order."""

    price: Optional[float] = Field(
        None, examples=[1.08000], description="New order price"
    )
    units: Optional[int] = Field(None, examples=[2000], description="New order size")
    stop_loss: Optional[float] = Field(
        None, examples=[1.07000], description="New stop loss price"
    )
    take_profit: Optional[float] = Field(
        None, examples=[1.10000], description="New take profit price"
    )
    timeInForce: Optional[str] = Field(
        None, examples=["GTC"], description="GTC/GTD/FOK/IOC"
    )
    gtdTime: Optional[str] = Field(
        None,
        examples=["2024-12-31T23:59:59Z"],
        description="Required if timeInForce=GTD",
    )


class ModifyTradeRequest(BaseModel):
    """Modify trade request. Updates SL/TP/trailing stop. Null value removes."""

    stop_loss: Optional[float] = Field(
        None, examples=[1.07000], description="Stop loss price. null=remove SL"
    )
    take_profit: Optional[float] = Field(
        None, examples=[1.10000], description="Take profit price. null=remove TP"
    )
    trailing_stop: Optional[float] = Field(
        None, examples=[0.0050], description="Trailing stop distance. null=remove TSL"
    )


class ClosePositionRequest(BaseModel):
    """Close position request. Closes position with optional side filter."""

    units: Optional[str] = Field(
        "ALL", examples=["ALL"], description="ALL closes all, or specify number"
    )
    side: Optional[str] = Field(
        "both", examples=["both"], description="long/short/both"
    )


class AccountConfigRequest(BaseModel):
    """Account configuration request. Updates account settings."""

    alias: Optional[str] = Field(
        None, examples=["My Trading Account"], description="Account nickname"
    )
    marginRate: Optional[str] = Field(
        None, examples=["0.02"], description="Margin rate (0.02 = 50:1 leverage)"
    )


class CloseTradeRequest(BaseModel):
    """Close trade request. Closes trade fully or partially."""

    units: Optional[str] = Field(
        None, examples=["200"], description="Units to close. null/ALL=full close"
    )


class TradeOrdersRequest(BaseModel):
    """Trade dependent orders request. Sets/modifies/cancels TP/SL/TSL/GSL."""

    takeProfit: Optional[dict] = Field(
        None, description='{"price":"1.15","timeInForce":"GTC"} or null'
    )
    stopLoss: Optional[dict] = Field(
        None, description='{"price":"1.10","timeInForce":"GTC"} or null'
    )
    trailingStopLoss: Optional[dict] = Field(
        None, description='{"distance":"0.005","timeInForce":"GTC"} or null'
    )
    guaranteedStopLoss: Optional[dict] = Field(
        None,
        description='GSL (UK/EU only). {"price":"1.09","timeInForce":"GTC"} or null',
    )


class ClientExtensionsRequest(BaseModel):
    """Client extensions request. Adds custom metadata tags."""

    clientExtensions: Optional[dict] = Field(
        None, description='{"id":"id","tag":"tag","comment":"comment"}'
    )
    tradeClientExtensions: Optional[dict] = Field(
        None, description="Trade extensions for orders"
    )


class MITOrderRequest(BaseModel):
    """MIT (Market-If-Touched) order request. Becomes market order when touched."""

    instrument: str = Field(
        ..., examples=["EUR_USD"], description="Instrument/currency pair"
    )
    units: int = Field(
        ..., examples=[1000], description="Order size. Positive=buy, negative=sell"
    )
    price: float = Field(
        ..., examples=[1.07500], description="Price that triggers market execution"
    )
    stop_loss: Optional[float] = Field(
        None, examples=[1.07000], description="Stop loss price (optional)"
    )
    take_profit: Optional[float] = Field(
        None, examples=[1.10000], description="Take profit price (optional)"
    )
    expiry: Optional[str] = Field(
        None, examples=["2024-12-31T23:59:59Z"], description="Order expiry RFC3339"
    )
    client_id: Optional[str] = Field(
        None, examples=["my-mit-001"], description="Custom order ID"
    )


# ──────────────────────────────────────────────
# Config
# ──────────────────────────────────────────────
OANDA_API_KEY = os.getenv("OANDA_API_KEY")
OANDA_ACCOUNT_ID = os.getenv("OANDA_ACCOUNT_ID")
OANDA_ENVIRONMENT = os.getenv("OANDA_ENVIRONMENT", "practice").strip().lower()
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
HOST = os.getenv("HOST", "127.0.0.1").strip()
REQUEST_TIMEOUT = int(os.getenv("REQUEST_TIMEOUT", 30))

# Circuit breaker configuration
CIRCUIT_BREAKER_THRESHOLD = int(os.getenv("CIRCUIT_BREAKER_THRESHOLD", 5))
CIRCUIT_BREAKER_TIMEOUT = int(os.getenv("CIRCUIT_BREAKER_TIMEOUT", 60))

if not OANDA_API_KEY or not OANDA_ACCOUNT_ID:
    raise ValueError("OANDA_API_KEY and OANDA_ACCOUNT_ID are required.")
if OANDA_ENVIRONMENT not in ("practice", "live"):
    raise ValueError(
        f"OANDA_ENVIRONMENT must be 'practice' or 'live', received: '{OANDA_ENVIRONMENT}'"
    )

risk_policy = RiskPolicy.from_env(OANDA_ENVIRONMENT)

if OANDA_ENVIRONMENT == "live":
    logger.warning("LIVE MODE — operations affect real money.")
    if not risk_policy.allow_live_trading:
        logger.warning(
            "Live account is read-only: set ALLOW_LIVE_TRADING=true to place orders."
        )
else:
    logger.info("PRACTICE MODE (demo).")

# A timeout keeps a slow OANDA response from hanging a request forever.
oanda_client = API(
    access_token=OANDA_API_KEY,
    environment=OANDA_ENVIRONMENT,
    request_params={"timeout": REQUEST_TIMEOUT},
)
stream_client = API(
    access_token=OANDA_API_KEY, environment=OANDA_ENVIRONMENT
)  # dedicated client for SSE streaming

circuit_breaker = CircuitBreaker(
    threshold=CIRCUIT_BREAKER_THRESHOLD,
    cooldown=CIRCUIT_BREAKER_TIMEOUT,
)

# ──────────────────────────────────────────────
# Pool PostgreSQL
# ──────────────────────────────────────────────
db_pool: asyncpg.Pool = None
db_optimizer: Optional[OptimizedConnectionPool] = None
use_optimized_pool: bool = os.getenv("USE_OPTIMIZED_POOL", "false").lower() == "true"


async def init_db(pool: asyncpg.Pool):
    async with pool.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS request_log (
                id            SERIAL PRIMARY KEY,
                created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                environment   TEXT NOT NULL,
                method        TEXT NOT NULL,
                path          TEXT NOT NULL,
                query_params  JSONB,
                request_body  JSONB,
                status_code   INTEGER NOT NULL,
                duration_ms   NUMERIC(10,2),
                response_body JSONB,
                error_code    TEXT,
                error_message TEXT,
                is_error      BOOLEAN NOT NULL DEFAULT FALSE
            );
            CREATE TABLE IF NOT EXISTS order_log (
                id              SERIAL PRIMARY KEY,
                created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                environment     TEXT NOT NULL,
                order_type      TEXT,
                instrument      TEXT,
                units           TEXT,
                price           TEXT,
                time_in_force   TEXT,
                stop_loss       TEXT,
                take_profit     TEXT,
                trailing_stop   TEXT,
                status          TEXT,
                oanda_order_id  TEXT,
                oanda_trade_id  TEXT,
                reject_reason   TEXT,
                raw_request     JSONB,
                raw_response    JSONB
            );
            CREATE TABLE IF NOT EXISTS trade_log (
                id           SERIAL PRIMARY KEY,
                created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                environment  TEXT NOT NULL,
                action       TEXT NOT NULL,
                trade_id     TEXT,
                instrument   TEXT,
                units        TEXT,
                price        TEXT,
                realized_pl  TEXT,
                raw_request  JSONB,
                raw_response JSONB
            );
            CREATE TABLE IF NOT EXISTS error_log (
                id            SERIAL PRIMARY KEY,
                created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                environment   TEXT NOT NULL,
                method        TEXT NOT NULL,
                path          TEXT NOT NULL,
                error_code    TEXT,
                error_message TEXT,
                reject_reason TEXT,
                request_body  JSONB,
                raw_response  JSONB
            );
            CREATE INDEX IF NOT EXISTS idx_req_created   ON request_log (created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_ord_created   ON order_log   (created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_ord_instr     ON order_log   (instrument);
            CREATE INDEX IF NOT EXISTS idx_trd_created   ON trade_log   (created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_err_created   ON error_log   (created_at DESC);
        """)
    logger.info("Database initialized.")


# ──────────────────────────────────────────────
# Helpers DB
# ──────────────────────────────────────────────
async def log_request(
    pool,
    method,
    path,
    query_params,
    request_body,
    status_code,
    duration_ms,
    response_body,
    error_code=None,
    error_message=None,
    is_error=False,
):
    try:
        async with pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO request_log
                    (environment,method,path,query_params,request_body,
                     status_code,duration_ms,response_body,error_code,error_message,is_error)
                VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)
            """,
                OANDA_ENVIRONMENT,
                method,
                path,
                json.dumps(query_params) if query_params else None,
                json.dumps(request_body) if request_body else None,
                status_code,
                duration_ms,
                json.dumps(response_body, default=str) if response_body else None,
                error_code,
                error_message,
                is_error,
            )
    except Exception as e:
        logger.error(f"log_request error: {e}")


async def log_order(
    pool,
    order_type,
    instrument,
    units,
    price,
    time_in_force,
    stop_loss,
    take_profit,
    trailing_stop,
    status,
    oanda_order_id,
    oanda_trade_id,
    reject_reason,
    raw_request,
    raw_response,
):
    try:
        async with pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO order_log
                    (environment,order_type,instrument,units,price,time_in_force,
                     stop_loss,take_profit,trailing_stop,status,
                     oanda_order_id,oanda_trade_id,reject_reason,raw_request,raw_response)
                VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15)
            """,
                OANDA_ENVIRONMENT,
                order_type,
                instrument,
                str(units) if units else None,
                str(price) if price else None,
                time_in_force,
                str(stop_loss) if stop_loss else None,
                str(take_profit) if take_profit else None,
                str(trailing_stop) if trailing_stop else None,
                status,
                oanda_order_id,
                oanda_trade_id,
                reject_reason,
                json.dumps(raw_request),
                json.dumps(raw_response, default=str),
            )
    except Exception as e:
        logger.error(f"log_order error: {e}")


async def log_trade_action(
    pool,
    action,
    trade_id,
    instrument,
    units,
    price,
    realized_pl,
    raw_request,
    raw_response,
):
    try:
        async with pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO trade_log
                    (environment,action,trade_id,instrument,units,price,realized_pl,raw_request,raw_response)
                VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)
            """,
                OANDA_ENVIRONMENT,
                action,
                trade_id,
                instrument,
                str(units) if units else None,
                str(price) if price else None,
                str(realized_pl) if realized_pl else None,
                json.dumps(raw_request),
                json.dumps(raw_response, default=str),
            )
    except Exception as e:
        logger.error(f"log_trade_action error: {e}")


async def log_error(
    pool,
    method,
    path,
    error_code,
    error_message,
    reject_reason,
    request_body,
    raw_response,
):
    try:
        async with pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO error_log
                    (environment,method,path,error_code,error_message,
                     reject_reason,request_body,raw_response)
                VALUES ($1,$2,$3,$4,$5,$6,$7,$8)
            """,
                OANDA_ENVIRONMENT,
                method,
                path,
                error_code,
                error_message,
                reject_reason,
                json.dumps(request_body) if request_body else None,
                json.dumps(raw_response, default=str) if raw_response else None,
            )
    except Exception as e:
        logger.error(f"log_error error: {e}")


# ──────────────────────────────────────────────
# OANDA error parser
# ──────────────────────────────────────────────
def parse_v20_error(e: V20Error) -> Dict[str, Any]:
    try:
        body = json.loads(str(e))
    except Exception:
        body = {"errorMessage": str(e)}

    error_code = body.get("errorCode", "UNKNOWN_ERROR")
    error_message = body.get("errorMessage", str(e))
    reject_reason = None
    for key in ("orderRejectTransaction", "tradeOrderRejectTransaction"):
        if key in body:
            reject_reason = body[key].get("rejectReason")
            break

    return {
        "errorCode": error_code,
        "errorMessage": error_message,
        "rejectReason": reject_reason,
        "raw": body,
    }


# ──────────────────────────────────────────────
# Lifespan
# ──────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    global db_pool, db_optimizer, logging_service

    # Allow skipping DB with env var for faster shutdown in tests
    skip_db = os.getenv("SKIP_DB_INIT", "false").lower() == "true" or not DATABASE_URL

    for i in range(5):
        try:
            if skip_db:
                logger.info(
                    "Database disabled (DATABASE_URL empty or SKIP_DB_INIT=true): audit log off."
                )
                break

            if use_optimized_pool:
                # Use optimized pool with caching and monitoring
                db_optimizer = await asyncio.wait_for(
                    create_optimized_pool(
                        DATABASE_URL,
                        min_size=int(os.getenv("DB_POOL_MIN_SIZE", 5)),
                        max_size=int(os.getenv("DB_POOL_MAX_SIZE", 20)),
                        enable_cache=os.getenv("DB_CACHE_ENABLED", "true").lower()
                        == "true",
                    ),
                    timeout=5.0,  # 5s timeout per attempt
                )
                db_pool = db_optimizer.pool
                logger.info(
                    "PostgreSQL optimized pool initialized (with caching and monitoring)."
                )
            else:
                # Standard pool with timeout
                db_pool = await asyncio.wait_for(
                    asyncpg.create_pool(DATABASE_URL, min_size=2, max_size=10),
                    timeout=5.0,
                )
                logger.info("PostgreSQL standard pool initialized.")

            await init_db(db_pool)
            logger.info("PostgreSQL connection established.")

            # Re-initialize logging service with database pool
            logging_service = LoggingService(
                config=logging_config, db_pool=db_pool, force_reinit=True
            )
            await logging_service.init_audit_table()
            logging_service.logger.info(
                "Enhanced logging service initialized with database pool"
            )

            break
        except asyncio.TimeoutError:
            logger.warning(f"PostgreSQL connection timeout ({i+1}/5)")
            if i < 4:
                try:
                    await asyncio.wait_for(asyncio.sleep(2), timeout=3.0)
                except asyncio.TimeoutError:
                    break  # Force exit if sleep times out
        except Exception as e:
            logger.warning(f"PostgreSQL unavailable ({i+1}/5): {e}")
            if i < 4:
                try:
                    await asyncio.wait_for(asyncio.sleep(2), timeout=3.0)
                except asyncio.TimeoutError:
                    break
    else:
        logger.error(
            "Could not connect to PostgreSQL. Server continues without DB logging."
        )

    yield

    # Graceful shutdown
    try:
        if db_optimizer:
            await asyncio.wait_for(db_optimizer.close(), timeout=5.0)
        elif db_pool:
            await asyncio.wait_for(db_pool.close(), timeout=5.0)
    except asyncio.TimeoutError:
        logger.warning("Database connection close timed out")
    except Exception as e:
        logger.warning(f"Error closing database: {e}")


# ──────────────────────────────────────────────
# App
# ──────────────────────────────────────────────
app = FastAPI(
    title="Oanda MCP Server",
    description="REST API OANDA v20 con logging a PostgreSQL, compatible con MCP",
    version=__version__,
    lifespan=lifespan,
)

# Cross-origin access is off unless CORS_ORIGINS lists trusted origins. The
# dashboard is served from the same origin and does not need it.
_cors = cors_origins()
if _cors:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "X-API-Key", "Content-Type"],
    )
app.add_middleware(APIKeyMiddleware)


@app.middleware("http")
async def request_context_middleware(request: Request, call_next):
    """Expose the current request to the rate limiter (per-client buckets)."""
    token = current_request.set(request)
    try:
        return await call_next(request)
    finally:
        current_request.reset(token)


app.add_middleware(SecurityHeadersMiddleware)

# ──────────────────────────────────────────────
# Enhanced Middleware logging with Metrics
# ──────────────────────────────────────────────
SKIP_LOG_PATHS = {"/", "/health", "/metrics", "/docs", "/openapi.json", "/redoc"}

SENSITIVE_HEADERS = {"authorization", "x-api-key", "cookie", "proxy-authorization"}
_background_tasks: set = set()


def _bg(coro: Any) -> "asyncio.Task[Any]":
    """Run a fire-and-forget task while keeping a reference until it ends."""
    task = asyncio.ensure_future(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task


@app.middleware("http")
async def enhanced_logging_middleware(request: Request, call_next):
    """Enhanced middleware with structured logging and metrics collection"""
    import uuid

    start = time.time()
    path = request.url.path
    method = request.method
    query = dict(request.query_params)
    correlation_id = str(uuid.uuid4())
    skip = (
        path in SKIP_LOG_PATHS
        or path.startswith("/dashboard")
        or path.startswith("/db/")
        or path.startswith("/pricing/stream")
    )

    body: Any = None

    # Log incoming request
    if not skip:
        try:
            if method in ("POST", "PATCH", "PUT"):
                try:
                    raw = await request.body()
                    body = json.loads(raw) if raw else None
                except Exception:
                    body = None

            headers = {
                k: ("<redacted>" if k.lower() in SENSITIVE_HEADERS else v)
                for k, v in request.headers.items()
            }
            logging_service.request_logger.log_request(
                method=method,
                path=path,
                query_params=query if query else None,
                headers=headers,
                body=body,
                correlation_id=correlation_id,
            )
        except Exception as e:
            logger.error(f"Error logging request: {e}")

    # Process request
    response = await call_next(request)
    duration = round((time.time() - start) * 1000, 2)

    # Log response and collect metrics
    if not skip:
        resp_bytes = b""
        try:
            chunks = []
            async for chunk in response.body_iterator:
                chunks.append(chunk)
            resp_bytes = b"".join(chunks)
            resp_size = len(resp_bytes)
            # The body iterator is consumed above, so the response must be
            # rebuilt from resp_bytes whatever happens while parsing it.
            try:
                resp_body = json.loads(resp_bytes.decode()) if resp_bytes else None
            except (ValueError, UnicodeDecodeError):
                resp_body = None
            # HTTPException bodies are wrapped as {"detail": {...}}
            if isinstance(resp_body, dict) and isinstance(
                resp_body.get("detail"), dict
            ):
                err_body = resp_body["detail"]
            else:
                err_body = resp_body if isinstance(resp_body, dict) else None
            is_error = response.status_code >= 400

            # Log response
            logging_service.request_logger.log_response(
                method=method,
                path=path,
                status_code=response.status_code,
                duration_ms=duration,
                response_size=resp_size,
                body=resp_body if not is_error else None,
            )

            # Record metrics
            await logging_service.metrics.record_request(
                endpoint=path,
                method=method,
                duration_ms=duration,
                status_code=response.status_code,
                response_size=resp_size,
            )

            # Log error details if applicable
            if is_error:
                logging_service.request_logger.log_error(
                    method=method,
                    path=path,
                    status_code=response.status_code,
                    error_code=err_body.get("errorCode") if err_body else None,
                    error_message=err_body.get("errorMessage") if err_body else None,
                    duration_ms=duration,
                )

            # Also log to database for audit trail (legacy support)
            if db_pool:
                _bg(
                    log_request(
                        db_pool,
                        method,
                        path,
                        query,
                        body,
                        response.status_code,
                        duration,
                        resp_body,
                        err_body.get("errorCode") if err_body and is_error else None,
                        err_body.get("errorMessage") if err_body and is_error else None,
                        is_error,
                    )
                )

        except Exception as e:
            logger.error(f"Enhanced middleware logging error: {e}")
        return Response(
            content=resp_bytes,
            status_code=response.status_code,
            headers=dict(response.headers),
            media_type=response.media_type,
        )

    return response


# ══════════════════════════════════════════════
# HEALTH
# ══════════════════════════════════════════════
@app.get("/", tags=["Health"], summary="Server Status")
async def root():
    """
    Root endpoint. Returns basic server health and environment info.

    **Response:**
    - message: Confirmation message
    - environment: 'practice' or 'live'
    - mode: LIVE or PRACTICE
    - status: Server health status
    - timestamp: Server time (ISO 8601)
    """
    return {
        "message": "Oanda MCP Server running!",
        "environment": OANDA_ENVIRONMENT,
        "mode": "LIVE" if OANDA_ENVIRONMENT == "live" else "PRACTICE",
        "status": "healthy",
        "timestamp": datetime.now().isoformat(),
    }


@app.get("/health", tags=["Health"], summary="Health Check")
async def health_check():
    """
    Comprehensive health check. Tests OANDA API connection, database, and circuit breaker status.

    **Returns:**
    - status: 'healthy' or 'unhealthy'
    - oanda_connection: 'ok' if OANDA reachable
    - db_connection: 'ok' or 'unavailable'
    - environment: Current environment
    - mode: LIVE or PRACTICE
    - currency: Account base currency
    - circuit_breaker_state: CLOSED, OPEN, or HALF_OPEN

    **Error scenarios:**
    - Circuit breaker OPEN: Returns 503 if too many failures
    - Database unavailable: Noted in db_connection field
    - OANDA unreachable: Error field populated
    """
    cb = circuit_breaker.get_status()
    if cb["state"] == "OPEN":
        return JSONResponse(
            status_code=503,
            content={
                "status": "unhealthy",
                "oanda_connection": "blocked",
                "db_connection": "ok" if db_pool else "unavailable",
                "environment": OANDA_ENVIRONMENT,
                "mode": "LIVE" if OANDA_ENVIRONMENT == "live" else "PRACTICE",
                "circuit_breaker": cb,
            },
        )
    try:
        r = accounts.AccountDetails(accountID=OANDA_ACCOUNT_ID)
        circuit_breaker.call(oanda_client.request, r)
        a = r.response["account"]
        return {
            "status": "healthy",
            "oanda_connection": "ok",
            "db_connection": "ok" if db_pool else "unavailable",
            "environment": OANDA_ENVIRONMENT,
            "mode": "LIVE" if OANDA_ENVIRONMENT == "live" else "PRACTICE",
            "currency": a.get("currency"),
            "auth_required": bool(get_api_key()),
            "risk": risk_policy.status(),
            "circuit_breaker": circuit_breaker.get_status(),
        }
    except CircuitBreakerOpenError as e:
        return JSONResponse(
            status_code=503,
            content={
                "status": "unhealthy",
                "error": str(e),
                "circuit_breaker": circuit_breaker.get_status(),
            },
        )
    except Exception as e:
        logger.error(f"Health check failed: {e}")
        return JSONResponse(
            status_code=503,
            content={
                "status": "unhealthy",
                "oanda_connection": "error",
                "environment": OANDA_ENVIRONMENT,
                "mode": "LIVE" if OANDA_ENVIRONMENT == "live" else "PRACTICE",
                "circuit_breaker": circuit_breaker.get_status(),
            },
        )


@app.get("/metrics", tags=["Health"], summary="System Metrics")
async def get_metrics():
    """
    Returns detailed circuit breaker, logging, and system metrics.

    **Metrics:**
    - circuit_breaker: Failure count, state, recovery attempts
    - logging: Request metrics per endpoint (count, latency, error rates)
    - environment: Current environment
    - mode: LIVE or PRACTICE
    - timestamp: Current time (ISO 8601)

    **Use cases:**
    - Monitor circuit breaker health
    - Track API performance and error rates
    - Analyze request patterns by endpoint
    - Detect when system is recovering
    """
    return {
        "circuit_breaker": circuit_breaker.get_status(),
        "logging": logging_service.get_metrics_summary(),
        "environment": OANDA_ENVIRONMENT,
        "mode": "LIVE" if OANDA_ENVIRONMENT == "live" else "PRACTICE",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


# ══════════════════════════════════════════════
# ACCOUNT
# ══════════════════════════════════════════════
@app.get("/account", tags=["Account"], summary="Get Full Account Details")
@rate_limit(50)
async def get_account_info():
    """
    Retrieves complete account information including balance, margin, positions, and trades.

    **Response includes:**
    - id: Account ID
    - alias: Account name/alias
    - currency: Base currency (usually USD)
    - unrealizedPL: Unrealized profit/loss on open trades
    - realizedPL: Realized profit/loss (lifetime)
    - marginUsed: Margin currently in use
    - marginAvailable: Available margin for new positions
    - marginRate: Account leverage ratio
    - positions: Open positions for each instrument
    - trades: Open trades
    - orders: Pending orders

    **HTTP Status:**
    - 200: Success
    - 400: Invalid parameters or API error
    - 503: Circuit breaker open (too many failures)

    **Rate limit:** 50 req/min per account
    """
    try:
        r = accounts.AccountDetails(accountID=OANDA_ACCOUNT_ID)
        circuit_breaker.call(oanda_client.request, r)
        return r.response
    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        err = parse_v20_error(e)
        if db_pool:
            _bg(
                log_error(
                    db_pool,
                    "GET",
                    "/account",
                    err["errorCode"],
                    err["errorMessage"],
                    err["rejectReason"],
                    None,
                    err["raw"],
                )
            )
        raise HTTPException(status_code=400, detail=err)
    except Exception as e:
        raise _internal_error(e)


@app.get("/account/summary", tags=["Account"], summary="Get Account Summary")
@rate_limit(50)
async def get_account_summary():
    """
    Retrieves lightweight account summary (balance, margin, P&L only).

    **Response includes:**
    - id, alias: Account identifiers
    - balance: Current balance
    - unrealizedPL: Open P&L
    - realizedPL: Closed P&L
    - marginUsed, marginAvailable: Margin metrics
    - marginRate: Leverage
    - createdByUserID: Admin who created account
    - createdTime: Account creation time
    - lastTransactionID: Most recent transaction ID

    **Difference from /account:**
    - Lighter response (no detailed position/trade arrays)
    - Faster response time
    - Same rate limit

    **Rate limit:** 50 req/min
    """
    try:
        r = accounts.AccountSummary(accountID=OANDA_ACCOUNT_ID)
        circuit_breaker.call(oanda_client.request, r)
        return r.response
    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


@app.get("/account/instruments", tags=["Account"], summary="List Available Instruments")
@rate_limit(50)
async def get_account_instruments(
    instruments: Optional[str] = Query(
        None, description="CSV filter: EUR_USD,GBP_USD,XAU_USD. Empty = all available"
    )
):
    """
    Lists all instruments (currency pairs, metals, indices, etc.) available for trading on this account.

    **Query Parameters:**
    - instruments: Optional CSV list to filter specific instruments. Ex: EUR_USD,GBP_USD,XAU_USD

    **Response (array) includes for each instrument:**
    - name: Instrument code (e.g., EUR_USD)
    - type: CURRENCY, METAL, INDEX, COMMODITY
    - displayName: Human-readable name
    - pipLocation: Decimal position of pip (usually -4)
    - maximumOrderUnits: Max trade size allowed
    - minimumTradeSize: Minimum order size
    - maximumTrailingStopDistance: Max trailing stop distance
    - minimumTrailingStopDistance: Min trailing stop distance
    - financing: Interest rates for holding positions
    - marginRate: Leverage factor

    **Use cases:**
    - Discover what's available for trading
    - Get instrument metadata (pip location, max size)
    - Verify instrument exists before placing order

    **Rate limit:** 50 req/min
    """
    try:
        params = {"instruments": instruments} if instruments else {}
        r = accounts.AccountInstruments(
            accountID=OANDA_ACCOUNT_ID, params=params or None
        )
        circuit_breaker.call(oanda_client.request, r)
        return r.response
    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


# ══════════════════════════════════════════════
# INSTRUMENTS
# ══════════════════════════════════════════════
@app.get(
    "/instruments/{instrument}/candles",
    tags=["Instruments"],
    summary="Get Historical Candles",
)
@rate_limit(50)
async def get_candles(
    instrument: str,
    price: str = Query(
        "M",
        description="M=mid, B=bid, A=ask, BA=bid+ask, MBA=all. Can combine: 'BM' for bid+mid",
    ),
    granularity: str = Query(
        "S5",
        description="S5 S10 S15 S30 M1 M2 M4 M5 M10 M15 M30 H1 H2 H3 H4 H6 H8 H12 D W M",
    ),
    count: int = Query(
        500, le=5000, description="Candles to return [1-5000]. Default: 500"
    ),
    from_time: Optional[str] = Query(
        None, alias="from", description="RFC3339 start time. Ex: 2024-01-15T10:00:00Z"
    ),
    to_time: Optional[str] = Query(
        None, alias="to", description="RFC3339 end time (required if from specified)"
    ),
    smooth: bool = Query(
        False, description="True: use previous close as open. False: default open"
    ),
    includeFirst: bool = Query(True, description="Include candle at 'from' timestamp"),
    dailyAlignment: int = Query(
        17, ge=0, le=23, description="Hour (0-23) for daily candle boundary"
    ),
    alignmentTimezone: str = Query(
        "America/New_York", description="Timezone for daily alignment (IANA name)"
    ),
    weeklyAlignment: str = Query(
        "Friday", description="Day for weekly alignment (Monday-Sunday)"
    ),
):
    """
    Retrieves OHLCV (Open, High, Low, Close, Volume) historical candles for an instrument.

    **Path Parameters:**
    - instrument: EUR_USD, GBP_USD, XAU_USD, etc.

    **Query Parameters:**

    **Time selection (use one method):**
    1. count only: Gets last N candles
    2. from + to: Gets candles in time range
    3. from + count: Gets count candles starting from time

    **Example queries:**
    - `?granularity=M5&count=100` - Last 100 5-minute candles
    - `?granularity=D&from=2024-01-01T00:00:00Z&to=2024-01-31T23:59:59Z` - Daily candles in January
    - `?price=MBA&granularity=H1` - Bid, mid, ask data hourly

    **Price components:**
    - M: Midpoint (bid + ask) / 2
    - B: Bid prices
    - A: Ask prices
    - BA: Both bid and ask
    - MBA: All three (bid, mid, ask)

    **Granularities:**
    - S5, S10, S15, S30: Seconds
    - M1-M30: Minutes
    - H1-H12: Hours
    - D: Daily
    - W: Weekly
    - M: Monthly

    **Response (per candle):**
    - time: Candle open time (RFC3339)
    - bid/mid/ask: {o, h, l, c} (open, high, low, close)
    - volume: Tick count
    - complete: true if candle closed, false if current/incomplete

    **Use cases:**
    - Technical analysis, backtesting
    - Drawing charts
    - Computing indicators (MA, RSI, MACD, etc.)

    **Rate limit:** 50 req/min

    **Note:** Alignment parameters (dailyAlignment, alignmentTimezone, weeklyAlignment) control
    when daily/weekly candles "roll" (e.g., NYSE closes at 5pm NY time, so dailyAlignment=17).
    """
    try:
        # Pre-flight validation
        try:
            validate_instrument_name(instrument)
            validate_candle_params(granularity, count, from_time, to_time)
            validate_price_component(price)
        except ValueError as e:
            raise handle_validation_error(str(e))
        params: Dict[str, Any] = {
            "granularity": granularity,
            "price": price,
            "smooth": str(smooth).lower(),
            "dailyAlignment": str(dailyAlignment),
            "alignmentTimezone": alignmentTimezone,
            "weeklyAlignment": weeklyAlignment,
        }
        if from_time and to_time:
            params["from"] = from_time
            params["to"] = to_time
            params["includeFirst"] = str(includeFirst).lower()
        elif from_time:
            params["from"] = from_time
            params["count"] = str(min(count, 5000))
            params["includeFirst"] = str(includeFirst).lower()
        else:
            # Without "from": count only, never send includeFirst
            params["count"] = str(min(count, 5000))
        r = instruments.InstrumentsCandles(instrument=instrument, params=params)
        circuit_breaker.call(oanda_client.request, r)
        return r.response
    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


@app.get("/instruments/{instrument}/orderbook", tags=["Instruments"])
@rate_limit(50)
async def get_orderbook(instrument: str, time: Optional[str] = Query(None)):
    try:
        r = instruments.InstrumentsOrderBook(
            instrument=instrument, params={"time": time} if time else {}
        )
        circuit_breaker.call(oanda_client.request, r)
        return r.response
    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


@app.get("/instruments/{instrument}/positionbook", tags=["Instruments"])
@rate_limit(50)
async def get_positionbook(instrument: str, time: Optional[str] = Query(None)):
    try:
        r = instruments.InstrumentsPositionBook(
            instrument=instrument, params={"time": time} if time else {}
        )
        circuit_breaker.call(oanda_client.request, r)
        return r.response
    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


@app.get("/historical/{instrument}", tags=["Instruments"])
@rate_limit(50)
async def get_historical_data(
    instrument: str, granularity: str = "D", count: int = 100
):
    return await get_candles(
        instrument=instrument,
        granularity=granularity,
        count=count,
        price="MBA",
        from_time=None,
        to_time=None,
    )


# ══════════════════════════════════════════════
# PRICING
# ══════════════════════════════════════════════
@app.get("/price/{instrument}", tags=["Pricing"], summary="Get Single Instrument Price")
@rate_limit(100)
async def get_current_price(instrument: str):
    """
    Retrieves current bid/ask prices for a single instrument.

    **Path Parameters:**
    - instrument: Currency pair (EUR_USD, GBP_USD, etc.)

    **Response includes:**
    - instrument: Requested instrument
    - time: Quote timestamp (RFC3339)
    - bid: Current bid price (price to sell)
    - ask: Current ask price (price to buy)
    - closeoutBid: Close-out bid price (if different)
    - closeoutAsk: Close-out ask price
    - tradeable: true if instrument available for trading
    - quoteHomeConversionFactors: Conversion to account currency (if requested)

    **Use cases:**
    - Get current market price before placing order
    - Monitor spread (ask - bid)
    - Real-time price monitoring

    **Rate limit:** 100 req/min

    **Note:** For continuous real-time prices, use `/pricing/stream` (Server-Sent Events).
    """
    try:
        # Pre-flight validation
        try:
            validate_instrument_name(instrument)
        except ValueError as e:
            raise handle_validation_error(str(e))

        r = pricing.PricingInfo(
            accountID=OANDA_ACCOUNT_ID, params={"instruments": instrument}
        )
        circuit_breaker.call(oanda_client.request, r)
        return r.response
    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


@app.get("/pricing", tags=["Pricing"], summary="Get Multiple Prices")
@rate_limit(100)
async def get_multiple_prices(
    instruments_param: str = Query(
        ..., alias="instruments", description="CSV: EUR_USD,GBP_USD,XAU_USD"
    ),
    since: Optional[str] = Query(
        None, description="RFC3339 timestamp. Only return prices changed after this"
    ),
    includeHomeConversions: bool = Query(
        False, description="Include conversion factors to base currency"
    ),
):
    """
    Retrieves current bid/ask prices for multiple instruments in one request.

    **Query Parameters:**
    - instruments (required): CSV list of instruments. Ex: EUR_USD,GBP_USD,XAU_USD,SPX500_USD
    - since: Optional RFC3339 timestamp. Only returns prices that changed after this time
    - includeHomeConversions: true to include conversion factors to account base currency

    **Response:**
    - prices: Array of price objects (same structure as /price/{instrument})
    - homeConversions: Optional conversion rates to base currency

    **Use cases:**
    - Batch price lookup (more efficient than multiple /price calls)
    - Dashboard/monitoring multiple instruments
    - Snapshot for algo trading

    **Example:**
    ```
    GET /pricing?instruments=EUR_USD,GBP_USD,XAU_USD&includeHomeConversions=true
    ```

    **Performance:**
    - Faster than calling /price/{instrument} multiple times
    - Single API request vs N requests
    - Use for monitoring dashboards

    **Rate limit:** 100 req/min
    """
    try:
        # Pre-flight validation
        try:
            # Validate each instrument in CSV list
            for inst in instruments_param.split(","):
                validate_instrument_name(inst.strip())
            if since:
                validate_rfc3339_datetime(since)
        except ValueError as e:
            raise handle_validation_error(str(e))

        params: Dict[str, Any] = {"instruments": instruments_param}
        if since:
            params["since"] = since
        if includeHomeConversions:
            params["includeHomeConversions"] = "true"
        r = pricing.PricingInfo(accountID=OANDA_ACCOUNT_ID, params=params)
        circuit_breaker.call(oanda_client.request, r)
        return r.response
    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


@app.get("/pricing/stream", tags=["Pricing"])
@rate_limit(100)
async def stream_prices(
    instruments_param: str = Query(
        ..., alias="instruments", description="CSV of instruments: EUR_USD,USD_CAD"
    ),
    snapshot: bool = Query(True, description="Send initial price snapshot on connect"),
    includeHomeConversions: bool = Query(
        False, description="Include conversion factors to base currency"
    ),
    max_ticks: int = Query(9999),
):
    """
    Real-time price stream via Server-Sent Events (SSE).
    Uses a separate thread to avoid blocking FastAPI event loop.
    """
    import queue
    import threading

    q: queue.Queue = queue.Queue(maxsize=500)
    stop_event = threading.Event()
    STOP = object()

    def _offer(item: Any) -> None:
        """Queue an item without ever blocking forever; drop the oldest if full."""
        while not stop_event.is_set():
            try:
                q.put(item, timeout=1)
                return
            except queue.Full:
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass

    def _stream_thread():
        """Runs blocking oandapyV20 stream in a separate thread."""
        s = pricing.PricingStream(
            accountID=OANDA_ACCOUNT_ID, params={"instruments": instruments_param}
        )
        try:
            n = 0
            for tick in stream_client.request(s):
                if stop_event.is_set():
                    break
                _offer(tick)
                if tick.get("type") == "PRICE":
                    n += 1
                    if max_ticks < 9999 and n >= max_ticks:
                        break
        except Exception as e:
            _offer({"type": "error", "message": str(e)})
        finally:
            try:
                s.terminate("stream closed")
            except Exception:
                pass
            _offer(STOP)

    t = threading.Thread(target=_stream_thread, daemon=True)
    t.start()

    async def event_generator():
        try:
            while True:
                try:
                    tick = await asyncio.to_thread(q.get, True, 15)
                except queue.Empty:
                    # Quiet market: keep the connection alive instead of failing
                    yield ": keep-alive\n\n"
                    continue
                if tick is STOP:
                    break
                yield f"data: {json.dumps(tick)}\n\n"
        finally:
            # Client disconnected or stream ended: stop the OANDA stream thread
            stop_event.set()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


# ══════════════════════════════════════════════
# ORDERS
# ══════════════════════════════════════════════
@app.get("/orders", tags=["Orders"])
@rate_limit(100)
async def get_orders(
    state: str = Query(
        "PENDING",
        description="Order state: PENDING (default), FILLED, TRIGGERED, CANCELLED",
    ),
    instrument: Optional[str] = Query(
        None, description="Filter by instrument. Ex: EUR_USD"
    ),
    count: int = Query(
        50, description="Maximum number of orders [default=50, max=500]"
    ),
    ids: Optional[str] = Query(
        None, description="CSV of OrderIDs to filter. Ex: 1,2,3"
    ),
    beforeID: Optional[str] = Query(
        None, description="Pagination: returns orders before this OrderID"
    ),
):
    """Lists account orders with filters. GET /v3/accounts/{accountID}/orders"""
    try:
        params: Dict[str, Any] = {"state": state, "count": min(count, 500)}
        if instrument:
            params["instrument"] = instrument
        if ids:
            params["ids"] = ids
        if beforeID:
            params["beforeID"] = beforeID
        r = orders.OrderList(accountID=OANDA_ACCOUNT_ID, params=params)
        circuit_breaker.call(oanda_client.request, r)
        return r.response
    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


@app.get("/orders/pending", tags=["Orders"])
@rate_limit(100)
async def get_pending_orders():
    try:
        r = orders.OrdersPending(accountID=OANDA_ACCOUNT_ID)
        circuit_breaker.call(oanda_client.request, r)
        return r.response
    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


@app.get("/order/{order_id}", tags=["Orders"])
@rate_limit(100)
async def get_order_details(order_id: str):
    try:
        r = orders.OrderDetails(accountID=OANDA_ACCOUNT_ID, orderID=order_id)
        circuit_breaker.call(oanda_client.request, r)
        return r.response
    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


def _price_str(value: Any) -> str:
    """Send prices with the precision the caller gave, never padded.

    OANDA rejects prices with more decimals than the instrument allows
    (for example 3 for USD_JPY), so values are not forced to 5 decimals.
    """
    from decimal import Decimal, InvalidOperation

    try:
        d = Decimal(str(value))
    except InvalidOperation:
        raise HTTPException(
            status_code=422,
            detail={
                "errorCode": "INVALID_PRICE",
                "errorMessage": f"Invalid price: {value!r}",
            },
        )
    text = format(d.normalize(), "f")
    return text


def _v20_http(e: V20Error) -> HTTPException:
    """Map an OANDA error to a meaningful HTTP status for the client.

    404 stays 404, 429 stays 429, OANDA 5xx becomes 502 (upstream failure),
    and any other OANDA rejection becomes 400.
    """
    code = getattr(e, "code", None)
    if code == 404:
        status = 404
    elif code == 429:
        status = 429
    elif isinstance(code, int) and code >= 500:
        status = 502
    else:
        status = 400
    return HTTPException(status_code=status, detail=parse_v20_error(e))


def _internal_error(e: Exception) -> HTTPException:
    """Log the real error and return a generic message (no internals to clients)."""
    logger.exception(f"Internal error: {e}")
    return HTTPException(
        status_code=500,
        detail={
            "errorCode": "INTERNAL_ERROR",
            "errorMessage": "Internal server error. See server logs.",
        },
    )


def _risk_error(e: RiskLimitError) -> HTTPException:
    return HTTPException(
        status_code=403, detail={"errorCode": e.code, "errorMessage": e.message}
    )


def _find_order_by_client_id(client_id: str) -> Optional[Dict[str, Any]]:
    """Look up an order by its client ID after a timeout, to avoid duplicates."""
    try:
        r = orders.OrderDetails(accountID=OANDA_ACCOUNT_ID, orderID=f"@{client_id}")
        oanda_client.request(r)
        return r.response
    except Exception:
        return None


def _build_order_payload(req: Dict[str, Any], order_type: str) -> Dict[str, Any]:
    order: Dict[str, Any] = {
        "type": order_type,
        "instrument": req["instrument"],
        "units": str(req["units"]),
        "positionFill": "DEFAULT",
    }
    if order_type == "MARKET":
        order["timeInForce"] = req.get("time_in_force", "FOK")
    elif order_type in ("LIMIT", "STOP", "MARKET_IF_TOUCHED"):
        order["price"] = _price_str(req["price"])
        order["timeInForce"] = "GTD" if req.get("expiry") else "GTC"
        if req.get("expiry"):
            order["gtdTime"] = req["expiry"]
    if req.get("stop_loss"):
        order["stopLossOnFill"] = {
            "price": _price_str(req["stop_loss"]),
            "timeInForce": "GTC",
        }
    if req.get("take_profit"):
        order["takeProfitOnFill"] = {
            "price": _price_str(req["take_profit"]),
            "timeInForce": "GTC",
        }
    if req.get("trailing_stop"):
        order["trailingStopLossOnFill"] = {
            "distance": _price_str(req["trailing_stop"]),
            "timeInForce": "GTC",
        }
    if req.get("client_id"):
        order["clientExtensions"] = {"id": req["client_id"]}
    return {"order": order}


async def _place_order(req: Dict[str, Any], order_type: str, request: Request):
    required = ["instrument", "units"] + (["price"] if order_type != "MARKET" else [])
    for f in required:
        if f not in req:
            raise HTTPException(
                status_code=422, detail={"errorMessage": f"Required field: {f}"}
            )

    # Pre-flight validation
    try:
        validate_order_params(req["instrument"], req["units"], req.get("price"))
        if req.get("time_in_force"):
            validate_time_in_force(req["time_in_force"])
        if req.get("stop_loss"):
            validate_price_range(req["stop_loss"], min_val=0)
        if req.get("take_profit"):
            validate_price_range(req["take_profit"], min_val=0)
        if req.get("trailing_stop"):
            validate_price_range(req["trailing_stop"], min_val=0)
        if req.get("expiry"):
            validate_rfc3339_datetime(req["expiry"])
    except ValueError as e:
        raise handle_validation_error(str(e))

    # Server-side risk controls (kill switch, live opt-in, size, allowlist, rate)
    try:
        risk_policy.check_new_order(str(req["instrument"]), req["units"])
    except RiskLimitError as e:
        raise _risk_error(e)

    # Every order gets a client ID so a retry after a timeout can be checked
    # instead of opening a duplicate position.
    if not req.get("client_id"):
        req["client_id"] = f"mcp-{uuid.uuid4().hex[:24]}"

    payload = _build_order_payload(req, order_type)
    try:
        r = orders.OrderCreate(accountID=OANDA_ACCOUNT_ID, data=payload)
        try:
            circuit_breaker.call(oanda_client.request, r)
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError):
            existing = _find_order_by_client_id(req["client_id"])
            if existing:
                return {
                    "warning": "OANDA response timed out; the order was found by client ID.",
                    "clientOrderID": req["client_id"],
                    **existing,
                }
            raise HTTPException(
                status_code=504,
                detail={
                    "errorCode": "ORDER_STATUS_UNKNOWN",
                    "errorMessage": "OANDA did not answer in time. Check GET /order/@<clientOrderID> before retrying.",
                    "clientOrderID": req["client_id"],
                },
            )
        resp = r.response

        status = (
            "FILLED"
            if "orderFillTransaction" in resp
            else "REJECTED" if "orderRejectTransaction" in resp else "CREATED"
        )
        oanda_order_id = resp.get("orderCreateTransaction", {}).get("id")
        oanda_trade_id = (
            resp.get("orderFillTransaction", {}).get("tradeOpened", {}).get("tradeID")
        )
        reject_reason = resp.get("orderRejectTransaction", {}).get("rejectReason")

        if db_pool:
            _bg(
                log_order(
                    db_pool,
                    order_type,
                    req["instrument"],
                    req["units"],
                    req.get("price"),
                    req.get(
                        "time_in_force", "FOK" if order_type == "MARKET" else "GTC"
                    ),
                    req.get("stop_loss"),
                    req.get("take_profit"),
                    req.get("trailing_stop"),
                    status,
                    oanda_order_id,
                    oanda_trade_id,
                    reject_reason,
                    payload,
                    resp,
                )
            )

        if status == "REJECTED":
            if db_pool:
                _bg(
                    log_error(
                        db_pool,
                        "POST",
                        request.url.path,
                        "ORDER_REJECTED",
                        "Order was rejected by OANDA",
                        reject_reason,
                        payload,
                        resp,
                    )
                )
            raise HTTPException(
                status_code=422,
                detail={
                    "errorCode": "ORDER_REJECTED",
                    "rejectReason": reject_reason,
                    "raw": resp,
                },
            )

        return resp

    except HTTPException:
        raise
    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        err = parse_v20_error(e)
        if db_pool:
            _bg(
                log_error(
                    db_pool,
                    "POST",
                    request.url.path,
                    err["errorCode"],
                    err["errorMessage"],
                    err["rejectReason"],
                    payload,
                    err["raw"],
                )
            )
            _bg(
                log_order(
                    db_pool,
                    order_type,
                    req.get("instrument"),
                    req.get("units"),
                    req.get("price"),
                    None,
                    None,
                    None,
                    None,
                    "ERROR",
                    None,
                    None,
                    err["errorCode"],
                    payload,
                    err["raw"],
                )
            )
        raise HTTPException(status_code=400, detail=err)
    except Exception as e:
        raise _internal_error(e)


@app.post(
    "/order/market", tags=["Orders"], summary="Place Market Order", status_code=201
)
@rate_limit(100)
async def place_market_order(order_request: MarketOrderRequest, request: Request):
    """
    Places a market order. Executes immediately at current market price.

    **Request Body:**
    - instrument: Currency pair (EUR_USD, GBP_USD, etc.)
    - units: Order size. Positive=long, negative=short
    - stop_loss: Optional stop loss price
    - take_profit: Optional take profit price
    - trailing_stop: Optional trailing stop distance
    - time_in_force: FOK (fill-or-kill) or IOC (immediate-or-cancel) - default: FOK
    - client_id: Optional custom ID for tracking

    **Response on success (201):**
    - orderCreateTransaction: Order creation details including ID, price, timestamp
    - orderFillTransaction: Fill details (only if FOK and immediate fill)
    - trades: Array of resulting trades

    **Response on rejection (422):**
    - errorCode: ORDER_REJECTED
    - rejectReason: Why order was rejected (insufficient margin, invalid size, etc.)

    **Examples of rejection reasons:**
    - INSUFFICIENT_MARGIN: Not enough margin for position
    - INVALID_ORDER: Order parameters invalid
    - MAX_ORDERS_FOR_ACCOUNT: Too many pending orders
    - FIFO_VIOLATION: FIFO rule violation (cannot open new position while losses open)

    **Rate limit:** 100 req/min

    **Error scenarios:**
    - 400: API error from OANDA
    - 422: Order rejected (insufficient margin, invalid parameters)
    - 503: Circuit breaker open (service unavailable)
    """
    return await _place_order(order_request.model_dump(), "MARKET", request)


@app.post("/order/limit", tags=["Orders"], summary="Place Limit Order", status_code=201)
@rate_limit(100)
async def place_limit_order(order_request: LimitOrderRequest, request: Request):
    """
    Places a limit order. Executes when price reaches or crosses the specified level.

    **Request Body:**
    - instrument: Currency pair
    - units: Order size
    - price: Limit entry price (order executes at this price or better)
    - stop_loss, take_profit: Optional protective orders
    - trailing_stop: Optional trailing stop
    - expiry: Optional expiration time (RFC3339). Omit for GTC (Good-til-Cancelled)
    - client_id: Optional custom ID

    **Order Lifetime:**
    - If expiry omitted: GTC (Good-til-Cancelled) - remains until filled/canceled
    - If expiry set: GTD (Good-til-Date) - expires at specified time

    **Response:**
    - Same as market order
    - Note: Order not immediately filled (PENDING status until price reached)

    **Common rejection reasons:**
    - Invalid price for instrument
    - Insufficient margin
    - Price in wrong direction (buy limit too high, sell limit too low)

    **Rate limit:** 100 req/min
    """
    return await _place_order(order_request.model_dump(), "LIMIT", request)


@app.post("/order/stop", tags=["Orders"], summary="Place Stop Order", status_code=201)
@rate_limit(100)
async def place_stop_order(order_request: StopOrderRequest, request: Request):
    """
    Places a stop order. Activates and becomes a market order when price touches/crosses specified level.

    **Request Body:**
    - instrument: Currency pair
    - units: Order size
    - price: Stop activation price (order activates when touched)
    - stop_loss, take_profit: Optional protective orders
    - expiry: Optional expiration time

    **Behavior:**
    - Order remains PENDING until price touches/crosses stop price
    - Once triggered, becomes market order at market price (not guaranteed at stop price)
    - Useful for entering breakout trades

    **Stop Order vs Stop Loss:**
    - Stop Order: Pending order that becomes market when triggered
    - Stop Loss: Risk management on open trade

    **Response:**
    - Same as market/limit orders

    **Rate limit:** 100 req/min
    """
    return await _place_order(order_request.model_dump(), "STOP", request)


@app.patch("/order/{order_id}", tags=["Orders"])
@rate_limit(100)
async def modify_order(order_id: str, order_update: ModifyOrderRequest):
    try:
        # OANDA OrderReplace requires the original order type in the body
        # Get current order to obtain it
        r_detail = orders.OrderDetails(accountID=OANDA_ACCOUNT_ID, orderID=order_id)
        circuit_breaker.call(oanda_client.request, r_detail)
        original = r_detail.response.get("order", {})
        order_type = original.get("type", "LIMIT")

        data = order_update.model_dump(exclude_none=True)
        if "units" in data:
            try:
                original_units = abs(float(original.get("units", "0")))
            except ValueError:
                original_units = 0.0
            if abs(float(data["units"])) > original_units:
                risk_policy.check_new_order(
                    original.get("instrument", ""), data["units"]
                )
        order_body: Dict[str, Any] = {
            "type": order_type,
            "instrument": original.get("instrument", ""),
            "units": (
                str(data["units"]) if "units" in data else original.get("units", "0")
            ),
            "timeInForce": data.get("timeInForce", original.get("timeInForce", "GTC")),
        }
        # price: required for LIMIT, STOP, MARKET_IF_TOUCHED
        if order_type in ("LIMIT", "STOP", "MARKET_IF_TOUCHED"):
            order_body["price"] = (
                str(data["price"]) if "price" in data else original.get("price", "0")
            )
        if "gtdTime" in data:
            order_body["gtdTime"] = data["gtdTime"]
        if data.get("stop_loss"):
            order_body["stopLossOnFill"] = {
                "price": _price_str(data["stop_loss"]),
                "timeInForce": "GTC",
            }
        elif "stopLossOnFill" in original:
            order_body["stopLossOnFill"] = original["stopLossOnFill"]
        if data.get("take_profit"):
            order_body["takeProfitOnFill"] = {
                "price": _price_str(data["take_profit"]),
                "timeInForce": "GTC",
            }
        elif "takeProfitOnFill" in original:
            order_body["takeProfitOnFill"] = original["takeProfitOnFill"]
        # Keep the rest of the original protection and tags: replacing an order
        # must not silently drop a trailing stop or client extensions.
        for key in (
            "trailingStopLossOnFill",
            "guaranteedStopLossOnFill",
            "clientExtensions",
            "tradeClientExtensions",
            "positionFill",
            "triggerCondition",
            "priceBound",
        ):
            if key in original and key not in order_body:
                order_body[key] = original[key]

        r = orders.OrderReplace(
            accountID=OANDA_ACCOUNT_ID, orderID=order_id, data={"order": order_body}
        )
        circuit_breaker.call(oanda_client.request, r)
        return r.response
    except RiskLimitError as e:
        raise _risk_error(e)
    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


@app.delete("/order/{order_id}", tags=["Orders"])
@rate_limit(100)
async def cancel_order(order_id: str):
    try:
        r = orders.OrderCancel(accountID=OANDA_ACCOUNT_ID, orderID=order_id)
        circuit_breaker.call_always(oanda_client.request, r)
        return r.response
    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


# ══════════════════════════════════════════════
# TRADES
# ══════════════════════════════════════════════
@app.get("/trades", tags=["Trades"])
@rate_limit(100)
async def get_trades(
    state: str = Query("OPEN"),
    instrument: Optional[str] = Query(None),
    count: int = Query(
        50, description="Maximum number of trades [default=50, max=500]"
    ),
    ids: Optional[str] = Query(
        None, description="CSV of TradeIDs to filter. Ex: 1,2,3"
    ),
    beforeID: Optional[str] = Query(
        None, description="Pagination: returns trades before this TradeID"
    ),
):
    try:
        params: Dict[str, Any] = {"state": state, "count": min(count, 500)}
        if instrument:
            params["instrument"] = instrument
        if ids:
            params["ids"] = ids  # CSV: "1,2,3"
        if beforeID:
            params["beforeID"] = beforeID
        r = trades.TradesList(accountID=OANDA_ACCOUNT_ID, params=params)
        circuit_breaker.call(oanda_client.request, r)
        return r.response

    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


@app.get("/trades/open", tags=["Trades"])
@rate_limit(100)
async def get_open_trades():
    try:
        r = trades.OpenTrades(accountID=OANDA_ACCOUNT_ID)
        circuit_breaker.call(oanda_client.request, r)
        return r.response

    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


@app.get("/trade/{trade_id}", tags=["Trades"])
@rate_limit(100)
async def get_trade_details(trade_id: str):
    try:
        r = trades.TradeDetails(accountID=OANDA_ACCOUNT_ID, tradeID=trade_id)
        circuit_breaker.call(oanda_client.request, r)
        return r.response

    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


@app.patch("/trade/{trade_id}", tags=["Trades"], summary="Modify Trade (PATCH)")
@rate_limit(100)
async def modify_trade(trade_id: str, trade_update: ModifyTradeRequest):
    """
    Modifies stop loss, take profit, or trailing stop of an open trade using PATCH.

    **Path Parameters:**
    - trade_id: ID of open trade to modify

    **Request Body:**
    - stop_loss: New SL price. null or omit to remove SL. Field must be present to update
    - take_profit: New TP price. null to remove TP
    - trailing_stop: New TSL distance. null to remove TSL

    **Behavior:**
    - Each field is independent (can update just SL, or just TP, etc.)
    - Pass null (not missing) to remove an order
    - Omit field entirely to leave unchanged

    **Examples:**

    1. Update just stop loss:
    ```json
    {"stop_loss": 1.0500}
    ```

    2. Remove stop loss but keep take profit:
    ```json
    {"stop_loss": null}
    ```

    3. Update SL and TP:
    ```json
    {"stop_loss": 1.0500, "take_profit": 1.0800}
    ```

    **Response:**
    - tradeOrdersFilledTransaction: Details of orders created/modified/closed
    - tradeOrdersCancelledTransaction: If closing orders

    **Alternative:** Use PUT /trade/{id}/orders for more control over all four order types (TP, SL, TSL, GSL).

    **Rate limit:** 100 req/min

    **Note:** Use this endpoint when modifying trade SL/TP. Use DELETE /order/{id} to cancel pending orders.
    """
    try:
        # Pre-flight validation
        try:
            validate_trade_params(trade_id)
        except ValueError as e:
            raise handle_validation_error(str(e))

        data: Dict[str, Any] = {}
        # exclude_unset=True: only include fields client explicitly sent
        update = trade_update.model_dump(exclude_unset=True)
        if "stop_loss" in update:
            val = update["stop_loss"]
            if val is not None:
                try:
                    validate_price_range(val, min_val=0)
                except ValueError as e:
                    raise handle_validation_error(str(e))
            # OANDA: send null to cancel, or the price object to set/modify
            data["stopLoss"] = (
                None
                if val is None
                else {"price": _price_str(val), "timeInForce": "GTC"}
            )
        if "take_profit" in update:
            val = update["take_profit"]
            if val is not None:
                try:
                    validate_price_range(val, min_val=0)
                except ValueError as e:
                    raise handle_validation_error(str(e))
            data["takeProfit"] = (
                None
                if val is None
                else {"price": _price_str(val), "timeInForce": "GTC"}
            )
        if "trailing_stop" in update:
            val = update["trailing_stop"]
            if val is not None:
                try:
                    validate_price_range(val, min_val=0)
                except ValueError as e:
                    raise handle_validation_error(str(e))
            data["trailingStopLoss"] = (
                None
                if val is None
                else {"distance": _price_str(val), "timeInForce": "GTC"}
            )
        if not data:
            raise HTTPException(
                status_code=400,
                detail={
                    "errorMessage": "Must send at least stop_loss, take_profit or trailing_stop"
                },
            )
        r = trades.TradeCRCDO(accountID=OANDA_ACCOUNT_ID, tradeID=trade_id, data=data)
        circuit_breaker.call_always(oanda_client.request, r)
        return r.response

    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


@app.put("/trade/{trade_id}/close", tags=["Trades"])
@rate_limit(100)
async def close_trade(trade_id: str, body: CloseTradeRequest = CloseTradeRequest()):
    """
    Closes a trade partially or fully.
    PUT /v3/accounts/{accountID}/trades/{tradeID}/close
    Body: { "units": "200" }  — omit or "ALL" for full close.
    IMPORTANT: units goes in JSON body (not query string) per OANDA docs.
    """
    try:
        units = body.units
        # Build body per OANDA spec: send {"units": N} for partial, {} for full close
        if units and str(units).upper() != "ALL":
            data = {"units": str(units)}
        else:
            data = {}  # OANDA default: closes ALL units
        r = trades.TradeClose(accountID=OANDA_ACCOUNT_ID, tradeID=trade_id, data=data)
        circuit_breaker.call_always(oanda_client.request, r)
        resp = r.response
        if db_pool:
            fill = resp.get("orderFillTransaction", {})
            _bg(
                log_trade_action(
                    db_pool,
                    "CLOSE",
                    trade_id,
                    fill.get("instrument"),
                    fill.get("units"),
                    fill.get("price"),
                    fill.get("pl"),
                    {"tradeID": trade_id, "units": units or "ALL"},
                    resp,
                )
            )
        return resp
    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


# ══════════════════════════════════════════════
# POSITIONS
# ══════════════════════════════════════════════
@app.get("/positions", tags=["Positions"])
@rate_limit(100)
async def get_all_positions():
    try:
        r = positions.PositionList(accountID=OANDA_ACCOUNT_ID)
        circuit_breaker.call(oanda_client.request, r)
        return r.response

    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


@app.get("/positions/open", tags=["Positions"])
@rate_limit(100)
async def get_open_positions():
    try:
        r = positions.OpenPositions(accountID=OANDA_ACCOUNT_ID)
        circuit_breaker.call(oanda_client.request, r)
        return r.response

    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


@app.get("/position/{instrument}", tags=["Positions"])
@rate_limit(100)
async def get_position_detail(instrument: str):
    try:
        r = positions.PositionDetails(accountID=OANDA_ACCOUNT_ID, instrument=instrument)
        circuit_breaker.call(oanda_client.request, r)
        return r.response

    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


@app.post("/position/close/{instrument}", tags=["Positions"])
@rate_limit(100)
async def close_position(
    instrument: str, body: ClosePositionRequest = ClosePositionRequest()
):
    """Closes a position for an instrument (all of it, or `units` of one side).

    Closing reduces risk, so it runs even while the circuit breaker is OPEN.
    """
    try:
        side = (body.side or "both").lower()
        units = (body.units or "ALL").strip().upper()
        if units != "ALL":
            try:
                if float(units) <= 0:
                    raise ValueError
            except ValueError:
                raise HTTPException(
                    status_code=422,
                    detail={
                        "errorCode": "INVALID_UNITS",
                        "errorMessage": "units must be 'ALL' or a positive number",
                    },
                )

        # Query current position to determine which sides exist
        pos_req = positions.PositionDetails(
            accountID=OANDA_ACCOUNT_ID, instrument=instrument
        )
        try:
            circuit_breaker.call_always(oanda_client.request, pos_req)
            pos = pos_req.response.get("position", {})
            long_units = float(pos.get("long", {}).get("units", "0"))
            short_units = float(pos.get("short", {}).get("units", "0"))
        except V20Error as e:
            if getattr(e, "code", None) == 404:
                long_units, short_units = 0.0, 0.0
            else:
                raise

        has_long = long_units > 0
        has_short = short_units < 0

        if side not in ("both", "", "long", "short"):
            raise HTTPException(
                status_code=422,
                detail={
                    "errorCode": "INVALID_SIDE",
                    "errorMessage": "side must be long, short or both",
                },
            )
        if units != "ALL" and side in ("both", "") and has_long and has_short:
            raise HTTPException(
                status_code=422,
                detail={
                    "errorCode": "SIDE_REQUIRED",
                    "errorMessage": "Both sides are open: set side to long or short for a partial close",
                },
            )

        # OANDA rejects a field for a side that doesn't exist — omit it, don't set to "0"
        close_data: Dict[str, str] = {}
        if side in ("both", "", "long") and has_long:
            close_data["longUnits"] = units
        if side in ("both", "", "short") and has_short:
            close_data["shortUnits"] = units
        if not close_data:
            which = f"{side} " if side in ("long", "short") else ""
            raise HTTPException(
                status_code=400,
                detail={"errorMessage": f"No open {which}position in {instrument}"},
            )

        r = positions.PositionClose(
            accountID=OANDA_ACCOUNT_ID, instrument=instrument, data=close_data
        )
        circuit_breaker.call_always(oanda_client.request, r)
        return r.response

    except HTTPException:
        raise
    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


# ══════════════════════════════════════════════
# TRANSACTIONS
# ══════════════════════════════════════════════
@app.get("/transactions", tags=["Transactions"])
@rate_limit(50)
async def get_transactions(
    from_time: Optional[str] = Query(
        None,
        alias="from",
        description="Start time RFC3339 [default=Account Creation Time]",
    ),
    to_time: Optional[str] = Query(
        None, alias="to", description="End time RFC3339 [default=Request Time]"
    ),
    pageSize: int = Query(
        100,
        alias="pageSize",
        description="Number of transactions per page [default=100, max=1000]",
    ),
    type: Optional[str] = Query(
        None,
        description="CSV filter of TransactionFilter: ORDER_FILL,ORDER_CANCEL,TRADE_UPDATE,TRADE_CLOSE,DAILY_FINANCING,etc.",
    ),
):
    try:
        params: Dict[str, Any] = {"pageSize": min(pageSize, 1000)}
        if from_time:
            params["from"] = from_time
        if to_time:
            params["to"] = to_time
        if type:
            params["type"] = type
        r = transactions.TransactionList(accountID=OANDA_ACCOUNT_ID, params=params)
        circuit_breaker.call(oanda_client.request, r)
        return r.response

    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


@app.get("/transaction/{transaction_id}", tags=["Transactions"])
@rate_limit(50)
async def get_transaction_detail(transaction_id: str):
    try:
        r = transactions.TransactionDetails(
            accountID=OANDA_ACCOUNT_ID, transactionID=transaction_id
        )
        circuit_breaker.call(oanda_client.request, r)
        return r.response

    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


@app.get("/transactions/range", tags=["Transactions"])
@rate_limit(50)
async def get_transactions_by_range(
    from_id: str = Query(...),
    to_id: str = Query(...),
    type: Optional[str] = Query(None),
):
    try:
        params: Dict[str, Any] = {"from": from_id, "to": to_id}
        if type:
            params["type"] = type
        r = transactions.TransactionIDRange(accountID=OANDA_ACCOUNT_ID, params=params)
        circuit_breaker.call(oanda_client.request, r)
        return r.response

    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


@app.get("/transactions/since/{transaction_id}", tags=["Transactions"])
@rate_limit(50)
async def get_transactions_since(transaction_id: str):
    try:
        r = transactions.TransactionsSinceID(
            accountID=OANDA_ACCOUNT_ID, params={"id": transaction_id}
        )
        circuit_breaker.call(oanda_client.request, r)
        return r.response

    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


# ══════════════════════════════════════════════
# ACCOUNT — additional endpoints
# ══════════════════════════════════════════════


@app.patch("/account/configuration", tags=["Account"])
@rate_limit(50)
async def configure_account(body: AccountConfigRequest):
    """
    Configures account: alias and/or marginRate.
    PATCH /v3/accounts/{accountID}/configuration
    """
    try:
        data: Dict[str, Any] = {}
        if body.alias:
            data["alias"] = body.alias
        if body.marginRate:
            data["marginRate"] = body.marginRate
        if not data:
            raise HTTPException(
                status_code=400, detail={"errorMessage": "Provide alias or marginRate"}
            )
        r = accounts.AccountConfiguration(accountID=OANDA_ACCOUNT_ID, data=data)
        circuit_breaker.call(oanda_client.request, r)
        return r.response

    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


@app.get("/account/changes", tags=["Account"])
@rate_limit(50)
async def get_account_changes(
    sinceTransactionID: str = Query(
        ..., description="Transaction ID from which to get changes"
    )
):
    """
    Polling account changes since a TransactionID.
    GET /v3/accounts/{accountID}/changes?sinceTransactionID=XXXX
    Useful for efficient state synchronization.
    """
    try:
        r = accounts.AccountChanges(
            accountID=OANDA_ACCOUNT_ID,
            params={"sinceTransactionID": sinceTransactionID},
        )
        circuit_breaker.call(oanda_client.request, r)
        return r.response

    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


# ══════════════════════════════════════════════
# PRICING — additional endpoints
# ══════════════════════════════════════════════


@app.get("/pricing/latest-candles", tags=["Pricing"])
@rate_limit(100)
async def get_latest_candles(
    candleSpecifications: str = Query(
        ..., description="CSV of specs: EUR_USD:S5:M,USD_CAD:M1:BM"
    ),
    units: float = Query(1.0),
    smooth: bool = Query(False),
    dailyAlignment: int = Query(17, ge=0, le=23),
    alignmentTimezone: str = Query("America/New_York"),
    weeklyAlignment: str = Query("Friday"),
):
    """
    Latest completed candles for instrument/granularity/price combinations.
    GET /v3/accounts/{accountID}/candles/latest
    """
    try:
        import requests as req_lib

        base_url = (
            "https://api-fxpractice.oanda.com"
            if OANDA_ENVIRONMENT == "practice"
            else "https://api-fxtrade.oanda.com"
        )
        url = f"{base_url}/v3/accounts/{OANDA_ACCOUNT_ID}/candles/latest"
        headers = {
            "Authorization": f"Bearer {OANDA_API_KEY}",
            "Content-Type": "application/json",
        }
        params: Dict[str, Any] = {
            "candleSpecifications": candleSpecifications,
            "units": str(units),
            "smooth": str(smooth).lower(),
            "dailyAlignment": str(dailyAlignment),
            "alignmentTimezone": alignmentTimezone,
            "weeklyAlignment": weeklyAlignment,
        }
        resp = req_lib.get(url, headers=headers, params=params, timeout=15)
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        raise _internal_error(e)


@app.get("/instruments/{instrument}/candles/account", tags=["Instruments"])
@rate_limit(100)
async def get_account_candles(
    instrument: str,
    granularity: str = Query(
        "M5", description="Granularity: S5 M1 M5 M15 M30 H1 H4 D W M"
    ),
    price: str = Query(
        "M", description="Component: M=mid B=bid A=ask BA=bid+ask MBA=all"
    ),
    count: int = Query(50, le=5000),
    units: float = Query(
        1.0, description="Units for weighted bid/ask VWAP calculation"
    ),
    smooth: bool = Query(False),
    from_time: Optional[str] = Query(None, alias="from"),
    to_time: Optional[str] = Query(None, alias="to"),
    includeFirst: bool = Query(True),
    dailyAlignment: int = Query(17, ge=0, le=23),
    alignmentTimezone: str = Query("America/New_York"),
    weeklyAlignment: str = Query("Friday"),
):
    """
    Candles with account context — uses units to calculate weighted bid/ask VWAP.
    Redirects to GET /v3/accounts/{accountID}/candles/latest with candleSpecifications.
    Documented in pricing-ep: GET /v3/accounts/{accountID}/candles/latest
    NOTE: The /v3/accounts/{id}/instruments/{id}/candles endpoint is NOT in official
    OANDA documentation. Candles-with-units functionality obtained via
    /v3/accounts/{accountID}/candles/latest (pricing-ep).
    """
    try:
        import requests as req_lib

        base_url = (
            "https://api-fxpractice.oanda.com"
            if OANDA_ENVIRONMENT == "practice"
            else "https://api-fxtrade.oanda.com"
        )
        # Use documented endpoint: GET /v3/accounts/{accountID}/candles/latest
        url = f"{base_url}/v3/accounts/{OANDA_ACCOUNT_ID}/candles/latest"
        headers = {
            "Authorization": f"Bearer {OANDA_API_KEY}",
            "Content-Type": "application/json",
        }
        # candleSpecifications format: INSTRUMENT:GRANULARITY:PRICE  (pricing-df: CandleSpecification)
        spec = f"{instrument}:{granularity}:{price}"
        params: Dict[str, Any] = {
            "candleSpecifications": spec,
            "units": str(units),
            "smooth": str(smooth).lower(),
            "dailyAlignment": str(dailyAlignment),
            "alignmentTimezone": alignmentTimezone,
            "weeklyAlignment": weeklyAlignment,
        }
        resp = req_lib.get(url, headers=headers, params=params, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        # Normalize response: extract first (and only) element from latestCandles
        # and return in same format as normal candles for MCP compatibility
        latest = data.get("latestCandles", [])
        if latest:
            entry = latest[0]
            return {
                "instrument": entry.get("instrument", instrument),
                "granularity": entry.get("granularity", granularity),
                "candles": entry.get("candles", []),
                "_source": "candles/latest",
                "_units": units,
            }
        return data
    except Exception as e:
        raise _internal_error(e)


# ══════════════════════════════════════════════
# ORDERS — additional endpoints
# ══════════════════════════════════════════════


@app.post("/order/mit", tags=["Orders"])
@rate_limit(100)
async def place_mit_order(order_request: MITOrderRequest, request: Request):
    """
    Places a MARKET_IF_TOUCHED order.
    Executes when price touches specified level (market entry).
    """
    return await _place_order(order_request.model_dump(), "MARKET_IF_TOUCHED", request)


@app.put("/order/{order_id}/client-extensions", tags=["Orders"])
@rate_limit(100)
async def update_order_client_extensions(order_id: str, body: ClientExtensionsRequest):
    """
    Updates client extensions of an order.
    PUT /v3/accounts/{accountID}/orders/{orderID}/clientExtensions
    """
    try:
        data: Dict[str, Any] = {}
        if body.clientExtensions:
            data["clientExtensions"] = body.clientExtensions
        if body.tradeClientExtensions:
            data["tradeClientExtensions"] = body.tradeClientExtensions
        r = orders.OrderClientExtensions(
            accountID=OANDA_ACCOUNT_ID, orderID=order_id, data=data
        )
        circuit_breaker.call(oanda_client.request, r)
        return r.response

    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


# ══════════════════════════════════════════════
# TRADES — additional endpoints
# ══════════════════════════════════════════════


@app.put("/trade/{trade_id}/orders", tags=["Trades"])
@rate_limit(100)
async def set_trade_orders(trade_id: str, body: TradeOrdersRequest):
    """
    Creates, modifies or cancels dependent trade orders (TP, SL, Trailing SL).
    PUT /v3/accounts/{accountID}/trades/{tradeID}/orders
    Send null to cancel existing order.
    More robust than PATCH /trade/{id} for managing SL/TP independently.
    """
    try:
        data: Dict[str, Any] = {}
        # If field comes explicitly, include it (even if null/None → cancels)
        body_dict = body.model_dump(exclude_unset=True)
        if "takeProfit" in body_dict:
            data["takeProfit"] = body_dict["takeProfit"]  # None = cancel
        if "stopLoss" in body_dict:
            data["stopLoss"] = body_dict["stopLoss"]
        if "trailingStopLoss" in body_dict:
            data["trailingStopLoss"] = body_dict["trailingStopLoss"]
        if "guaranteedStopLoss" in body_dict:
            data["guaranteedStopLoss"] = body_dict[
                "guaranteedStopLoss"
            ]  # GSLO enabled accounts only
        r = trades.TradeCRCDO(accountID=OANDA_ACCOUNT_ID, tradeID=trade_id, data=data)
        circuit_breaker.call_always(oanda_client.request, r)
        return r.response

    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


@app.put("/trade/{trade_id}/client-extensions", tags=["Trades"])
@rate_limit(100)
async def update_trade_client_extensions(trade_id: str, body: ClientExtensionsRequest):
    """
    Updates client extensions of a trade.
    PUT /v3/accounts/{accountID}/trades/{tradeID}/clientExtensions
    """
    try:
        data: Dict[str, Any] = {}
        if body.clientExtensions:
            data["clientExtensions"] = body.clientExtensions
        r = trades.TradeClientExtensions(
            accountID=OANDA_ACCOUNT_ID, tradeID=trade_id, data=data
        )
        circuit_breaker.call(oanda_client.request, r)
        return r.response

    except CircuitBreakerOpenError as e:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "CIRCUIT_BREAKER_OPEN",
                "errorMessage": str(e),
                "retryAfter": e.cooldown_remaining,
            },
        )
    except V20Error as e:
        raise _v20_http(e)
    except Exception as e:
        raise _internal_error(e)


# ══════════════════════════════════════════════
# DATABASE ENDPOINTS (for dashboard)
# ══════════════════════════════════════════════
def _db_check():
    if not db_pool:
        raise HTTPException(
            status_code=503, detail={"errorMessage": "Database unavailable"}
        )


@app.get("/db/requests", tags=["Database"])
async def db_get_requests(limit: int = Query(50), only_errors: bool = Query(False)):
    _db_check()
    async with db_pool.acquire() as conn:
        where = "WHERE is_error = TRUE" if only_errors else ""
        rows = await conn.fetch(
            f"SELECT * FROM request_log {where} ORDER BY created_at DESC LIMIT $1",
            limit,
        )
        return [dict(r) for r in rows]


@app.get("/db/orders", tags=["Database"])
async def db_get_orders(
    limit: int = Query(50), instrument: Optional[str] = Query(None)
):
    _db_check()
    async with db_pool.acquire() as conn:
        if instrument:
            rows = await conn.fetch(
                "SELECT * FROM order_log WHERE instrument=$1 ORDER BY created_at DESC LIMIT $2",
                instrument,
                limit,
            )
        else:
            rows = await conn.fetch(
                "SELECT * FROM order_log ORDER BY created_at DESC LIMIT $1", limit
            )
        return [dict(r) for r in rows]


@app.get("/db/trades", tags=["Database"])
async def db_get_trades(limit: int = Query(50)):
    _db_check()
    async with db_pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT * FROM trade_log ORDER BY created_at DESC LIMIT $1", limit
        )
        return [dict(r) for r in rows]


@app.get("/db/errors", tags=["Database"])
async def db_get_errors(limit: int = Query(50)):
    _db_check()
    async with db_pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT * FROM error_log ORDER BY created_at DESC LIMIT $1", limit
        )
        return [dict(r) for r in rows]


@app.get("/db/stats", tags=["Database"])
async def db_get_stats():
    _db_check()
    async with db_pool.acquire() as conn:
        return {
            "total_requests": await conn.fetchval("SELECT COUNT(*) FROM request_log"),
            "total_errors": await conn.fetchval("SELECT COUNT(*) FROM error_log"),
            "total_orders": await conn.fetchval("SELECT COUNT(*) FROM order_log"),
            "filled_orders": await conn.fetchval(
                "SELECT COUNT(*) FROM order_log WHERE status='FILLED'"
            ),
            "rejected_orders": await conn.fetchval(
                "SELECT COUNT(*) FROM order_log WHERE status='REJECTED'"
            ),
            "total_trades": await conn.fetchval("SELECT COUNT(*) FROM trade_log"),
        }


@app.get("/db-stats", tags=["Database"])
async def db_optimization_stats():
    """Enhanced database statistics including connection pool, cache, and query performance metrics"""
    _db_check()

    stats = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "pool_config": {
            "min_size": db_optimizer.min_size if db_optimizer else "N/A",
            "max_size": db_optimizer.max_size if db_optimizer else "N/A",
            "optimized": use_optimized_pool,
        },
        "cache": {
            "enabled": db_optimizer is not None and db_optimizer.cache is not None,
        },
    }

    # Get basic database stats
    async with db_pool.acquire() as conn:
        stats["database"] = {
            "total_requests": await conn.fetchval("SELECT COUNT(*) FROM request_log"),
            "total_errors": await conn.fetchval("SELECT COUNT(*) FROM error_log"),
            "total_orders": await conn.fetchval("SELECT COUNT(*) FROM order_log"),
            "filled_orders": await conn.fetchval(
                "SELECT COUNT(*) FROM order_log WHERE status='FILLED'"
            ),
            "rejected_orders": await conn.fetchval(
                "SELECT COUNT(*) FROM order_log WHERE status='REJECTED'"
            ),
            "total_trades": await conn.fetchval("SELECT COUNT(*) FROM trade_log"),
        }

    # Add optimization stats if using optimized pool
    if db_optimizer:
        try:
            opt_stats = await db_optimizer.get_stats()
            stats["optimization"] = opt_stats
        except Exception as e:
            logger.warning(f"Could not retrieve optimization stats: {e}")
            stats["optimization"] = {"error": str(e)}
    else:
        stats["optimization"] = {
            "status": "Optimized pool not enabled (USE_OPTIMIZED_POOL=false)"
        }

    return stats


# ══════════════════════════════════════════════
# GLOBAL ERROR HANDLER
# ══════════════════════════════════════════════
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error(f"Global exception at {request.url.path}: {exc}")
    return JSONResponse(
        status_code=500,
        content={
            "errorCode": "INTERNAL_ERROR",
            "errorMessage": "Internal server error. See server logs.",
        },
    )


# ══════════════════════════════════════════════
# DASHBOARD
# ══════════════════════════════════════════════
from fastapi.responses import HTMLResponse
import pathlib


@app.get("/dashboard", tags=["Dashboard"], response_class=HTMLResponse)
async def dashboard():
    """Server visual dashboard."""
    html_path = pathlib.Path(__file__).parent / "static" / "dashboard.html"
    if html_path.exists():
        return HTMLResponse(content=html_path.read_text(encoding="utf-8"))
    return HTMLResponse(content="<h2>dashboard.html not found</h2>", status_code=404)


# ══════════════════════════════════════════════
# MCP — Model Context Protocol
# Correct MCP protocol implementation over SSE
# compatible with Claude Desktop.
#
# Flow:
#   1. Claude Desktop does GET /sse
#   2. Server sends "endpoint" event with channel URL
#   3. Claude Desktop does POST /messages with JSON-RPC
#   4. Server responds via SSE to client channel
# ══════════════════════════════════════════════

import uuid
from collections import defaultdict

# Message queue per session_id
mcp_queues: dict = {}
MAX_MCP_SESSIONS = int(os.getenv("MAX_MCP_SESSIONS", 20))

MCP_TOOLS = [
    {
        "name": "account",
        "description": "Manages OANDA account. Query balance/NAV/margin, available instruments, recent changes and configuration.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "description": "get=full account, summary=summary, instruments=list instruments, changes=changes since transactionID, configure=modify alias/margin",
                    "enum": ["get", "summary", "instruments", "changes", "configure"],
                },
                "sinceTransactionID": {
                    "type": "string",
                    "description": "[changes] Transaction ID from which to get changes",
                },
                "instruments": {
                    "type": "string",
                    "description": "[instruments] Comma-separated list. Empty = all",
                },
                "alias": {
                    "type": "string",
                    "description": "[configure] New account alias",
                },
                "marginRate": {
                    "type": "string",
                    "description": "[configure] New margin rate. Ex: '0.02' for 2%",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "instrument",
        "description": "Instrument market data: historical OHLCV candles, order book and position book.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "description": "candles=OHLCV candles (GET /v3/instruments/{id}/candles), candles_account=latest candle with units-weighted VWAP (GET /v3/accounts/{id}/candles/latest), orderbook=pending orders by price, positionbook=open positions by price",
                    "enum": ["candles", "candles_account", "orderbook", "positionbook"],
                },
                "instrument": {
                    "type": "string",
                    "description": "Required. Ex: EUR_USD, XAU_USD, SPX500_USD",
                },
                "granularity": {
                    "type": "string",
                    "description": "[candles] S5 S10 S15 S30 M1 M2 M4 M5 M10 M15 M30 H1 H2 H3 H4 H6 H8 H12 D W M. Default: S5 (OANDA default)",
                },
                "price": {
                    "type": "string",
                    "description": "[candles/candles_account] Price component: M=mid (default), B=bid, A=ask, BA=bid+ask, MBA=all. Free combinations of M B A",
                },
                "count": {
                    "type": "integer",
                    "description": "[candles] Number of candles. Default: 500, max: 5000. Do not use with from+to",
                },
                "from_time": {
                    "type": "string",
                    "description": "[candles] Start date RFC3339. Ex: 2024-01-15T00:00:00Z",
                },
                "to_time": {
                    "type": "string",
                    "description": "[candles] End date RFC3339",
                },
                "units": {
                    "type": "string",
                    "description": "[candles_account] Position size for VWAP. Default: 1",
                },
                "time": {
                    "type": "string",
                    "description": "[orderbook/positionbook] RFC3339 timestamp for historical snapshot",
                },
            },
            "required": ["action", "instrument"],
        },
    },
    {
        "name": "pricing",
        "description": "Real-time bid/ask prices for one or multiple instruments. Latest completed candle multi-instrument.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "description": "get_price=price of one instrument, get_prices=prices of multiple, latest_candles=latest completed candle of multiple",
                    "enum": ["get_price", "get_prices", "latest_candles"],
                },
                "instrument": {
                    "type": "string",
                    "description": "[get_price] Single instrument. Ex: EUR_USD",
                },
                "instruments": {
                    "type": "string",
                    "description": "[get_prices/latest_candles] Comma-separated list. Ex: EUR_USD,GBP_USD",
                },
                "candleSpecifications": {
                    "type": "string",
                    "description": "[latest_candles] CSV format INSTRUMENT:GRAN:PRICE. Ex: EUR_USD:M5:M,GBP_USD:M1:BA. Priority over instruments",
                },
                "granularity": {
                    "type": "string",
                    "description": "[latest_candles] Default: S5",
                },
                "price": {
                    "type": "string",
                    "description": "[latest_candles] M=mid B=bid A=ask BA=bid+ask. Default: M",
                },
                "since": {
                    "type": "string",
                    "description": "[get_prices] Only prices updated since this RFC3339 timestamp",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "order",
        "description": "Manages OANDA orders: query, create (market/limit/stop/MIT), modify and cancel.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "description": "list=list orders, pending=pending orders, get=detail by ID, place_market=market order, place_limit=limit order, place_stop=stop order, place_mit=market-if-touched, modify=modify order, cancel=cancel order, tag=tag with client extensions",
                    "enum": [
                        "list",
                        "pending",
                        "get",
                        "place_market",
                        "place_limit",
                        "place_stop",
                        "place_mit",
                        "modify",
                        "cancel",
                        "tag",
                    ],
                },
                "order_id": {
                    "type": "string",
                    "description": "[get/modify/cancel] Order ID",
                },
                "instrument": {
                    "type": "string",
                    "description": "[place_*] Ex: EUR_USD",
                },
                "units": {
                    "type": "integer",
                    "description": "[place_*] Positive=buy long, negative=sell short",
                },
                "price": {
                    "type": "number",
                    "description": "[place_limit/stop/mit, modify] Entry or activation price",
                },
                "stop_loss": {"type": "number", "description": "Stop loss price"},
                "take_profit": {"type": "number", "description": "Take profit price"},
                "trailing_stop": {
                    "type": "number",
                    "description": "[place_market] Trailing stop distance in pips",
                },
                "state": {
                    "type": "string",
                    "description": "[list] PENDING, FILLED, CANCELLED. Default: PENDING",
                },
                "count": {
                    "type": "integer",
                    "description": "[list] Maximum orders. Default: 50",
                },
                "client_id": {
                    "type": "string",
                    "description": "[tag] Custom ID to identify order. Ex: my-strategy-001",
                },
                "client_tag": {
                    "type": "string",
                    "description": "[tag] Free tag. Ex: breakout",
                },
                "client_comment": {
                    "type": "string",
                    "description": "[tag] Free comment",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "trade",
        "description": "Manages active and closed OANDA trades: query, close full/partial, modify SL/TP/trailing stop.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "description": "list=list trades, list_open=open trades, get=detail by ID, close=close trade, modify=modify SL/TP via PATCH, set_orders=set SL/TP via direct PUT, tag=tag with client extensions",
                    "enum": [
                        "list",
                        "list_open",
                        "get",
                        "close",
                        "modify",
                        "set_orders",
                        "tag",
                    ],
                },
                "trade_id": {
                    "type": "string",
                    "description": "[get/close/modify/set_orders] Trade ID",
                },
                "units": {
                    "type": "string",
                    "description": "[close] Units to close (positive). Default: ALL (full close)",
                },
                "stop_loss": {
                    "type": "number",
                    "description": "[modify/set_orders] SL price (omit=no change, null=cancel)",
                },
                "take_profit": {
                    "type": "number",
                    "description": "[modify/set_orders] TP price (omit=no change, null=cancel)",
                },
                "trailing_stop": {
                    "type": "number",
                    "description": "[modify/set_orders] Trailing stop distance in price (omit=no change, null=cancel)",
                },
                "guaranteed_stop": {
                    "type": "number",
                    "description": "[set_orders] Guaranteed SL price. Only accounts with GSLO enabled (UK/EU). null=cancel",
                },
                "state": {
                    "type": "string",
                    "description": "[list] State: OPEN (default), CLOSED, CLOSE_WHEN_TRADEABLE, ALL",
                },
                "instrument": {
                    "type": "string",
                    "description": "[list] Filter by instrument. Ex: EUR_USD",
                },
                "count": {
                    "type": "integer",
                    "description": "[list] Maximum trades. Default: 50, max: 500",
                },
                "ids": {
                    "type": "string",
                    "description": "[list] Filter by specific IDs (CSV). Ex: '1,2,3'",
                },
                "before_id": {
                    "type": "string",
                    "description": "[list] Pagination: returns trades before this TradeID",
                },
                "client_id": {
                    "type": "string",
                    "description": "[tag] Custom ID. Ex: my-trade-001",
                },
                "client_tag": {
                    "type": "string",
                    "description": "[tag] Free tag. Ex: scalp",
                },
                "client_comment": {
                    "type": "string",
                    "description": "[tag] Free comment",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "position",
        "description": "Query and close OANDA positions. A position can have long and short sides simultaneously.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "description": "list_all=all positions, list_open=open positions, get=detail of one instrument, close=close position",
                    "enum": ["list_all", "list_open", "get", "close"],
                },
                "instrument": {
                    "type": "string",
                    "description": "[get/close] Ex: EUR_USD",
                },
                "side": {
                    "type": "string",
                    "description": "[close] long, short or both. Default: both (closes what exists)",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "transaction",
        "description": "OANDA transaction history: executed operations, orders, daily financing and margin changes.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "description": "list=latest N transactions with detail, get=specific transaction by ID, range=transactions between two IDs, since=transactions since an ID",
                    "enum": ["list", "get", "range", "since"],
                },
                "transaction_id": {
                    "type": "string",
                    "description": "[get/since] Transaction ID. Ex: 29307",
                },
                "from_id": {
                    "type": "string",
                    "description": "[range] Initial ID inclusive. Ex: 29200",
                },
                "to_id": {
                    "type": "string",
                    "description": "[range] Final ID inclusive. Ex: 29307",
                },
                "count": {
                    "type": "integer",
                    "description": "[list] Number of recent transactions. Default: 50",
                },
                "from_time": {
                    "type": "string",
                    "description": "[list] Start date RFC3339",
                },
                "to_time": {"type": "string", "description": "[list] End date RFC3339"},
                "type": {
                    "type": "string",
                    "description": "Type filter: ORDER_FILL, TRADE_UPDATE, DAILY_FINANCING, MARGIN_CALL_ENTER, etc",
                },
            },
            "required": ["action"],
        },
    },
]


class ToolError(Exception):
    """An MCP tool call that the API answered with an error status."""

    def __init__(self, status_code: int, body: Any) -> None:
        super().__init__(f"HTTP {status_code}")
        self.status_code = status_code
        self.body = body


def _tool_result(resp: Any) -> Any:
    """Return the JSON body, raising ToolError for HTTP 4xx/5xx answers."""
    try:
        body = resp.json()
    except ValueError:
        body = {"text": resp.text}
    if resp.status_code >= 400:
        raise ToolError(resp.status_code, body)
    return body


async def _execute_tool(name: str, args: dict) -> dict:
    """Executes an MCP tool grouped by OANDA category."""
    import httpx, re

    internal_host = HOST if HOST not in ("0.0.0.0", "::", "") else "127.0.0.1"
    base = f"http://{internal_host}:{int(os.getenv('PORT', 8000))}"
    action = args.get("action", "")

    headers = {"Authorization": f"Bearer {get_api_key()}"} if get_api_key() else {}
    async with httpx.AsyncClient(
        timeout=REQUEST_TIMEOUT + 5, headers=headers
    ) as client:

        # ── ACCOUNT ──────────────────────────────────────────────────────────
        if name == "account":
            if action == "get":
                return _tool_result(await client.get(f"{base}/account"))
            elif action == "summary":
                return _tool_result(await client.get(f"{base}/account/summary"))
            elif action == "instruments":
                params = {}
                if args.get("instruments"):
                    params["instruments"] = args["instruments"]
                return _tool_result(
                    await client.get(f"{base}/account/instruments", params=params)
                )
            elif action == "changes":
                return _tool_result(
                    await client.get(
                        f"{base}/account/changes",
                        params={"sinceTransactionID": args["sinceTransactionID"]},
                    )
                )
            elif action == "configure":
                body = {}
                if args.get("alias"):
                    body["alias"] = args["alias"]
                if args.get("marginRate"):
                    body["marginRate"] = args["marginRate"]
                return _tool_result(
                    await client.patch(f"{base}/account/configuration", json=body)
                )

        # ── INSTRUMENT ───────────────────────────────────────────────────────
        elif name == "instrument":
            inst = args["instrument"]
            if action == "candles":
                params = {
                    "granularity": args.get("granularity", "S5"),
                    "price": args.get("price", "M"),
                    "count": args.get("count", 500),
                }
                if args.get("from_time"):
                    params["from"] = args["from_time"]
                if args.get("to_time"):
                    params["to"] = args["to_time"]
                return _tool_result(
                    await client.get(
                        f"{base}/instruments/{inst}/candles", params=params
                    )
                )
            elif action == "candles_account":
                # Uses GET /v3/accounts/{id}/candles/latest internally (documented pricing-ep)
                params = {
                    "granularity": args.get("granularity", "M5"),
                    "price": args.get("price", "M"),
                    "count": args.get("count", 50),
                    "units": str(args.get("units", "1")),
                }
                if args.get("from_time"):
                    params["from"] = args["from_time"]
                if args.get("to_time"):
                    params["to"] = args["to_time"]
                return _tool_result(
                    await client.get(
                        f"{base}/instruments/{inst}/candles/account", params=params
                    )
                )
            elif action == "orderbook":
                params = {}
                if args.get("time"):
                    params["time"] = args["time"]
                return _tool_result(
                    await client.get(
                        f"{base}/instruments/{inst}/orderbook", params=params
                    )
                )
            elif action == "positionbook":
                params = {}
                if args.get("time"):
                    params["time"] = args["time"]
                return _tool_result(
                    await client.get(
                        f"{base}/instruments/{inst}/positionbook", params=params
                    )
                )

        # ── PRICING ──────────────────────────────────────────────────────────
        elif name == "pricing":
            if action == "get_price":
                return _tool_result(
                    await client.get(f"{base}/price/{args['instrument']}")
                )
            elif action == "get_prices":
                params = {"instruments": args["instruments"]}
                if args.get("since"):
                    params["since"] = args["since"]
                return _tool_result(await client.get(f"{base}/pricing", params=params))
            elif action == "latest_candles":
                if args.get("candleSpecifications"):
                    specs = args["candleSpecifications"]
                else:
                    gran = args.get("granularity", "S5")
                    price = args.get("price", "M")
                    specs = ",".join(
                        f"{i.strip()}:{gran}:{price}"
                        for i in args.get("instruments", "").split(",")
                        if i.strip()
                    )
                return _tool_result(
                    await client.get(
                        f"{base}/pricing/latest-candles",
                        params={"candleSpecifications": specs},
                    )
                )

        # ── ORDER ────────────────────────────────────────────────────────────
        elif name == "order":
            if action == "list":
                params = {
                    "state": args.get("state", "PENDING"),
                    "count": args.get("count", 50),
                }
                if args.get("instrument"):
                    params["instrument"] = args["instrument"]
                return _tool_result(await client.get(f"{base}/orders", params=params))
            elif action == "pending":
                return _tool_result(await client.get(f"{base}/orders/pending"))
            elif action == "get":
                return _tool_result(
                    await client.get(f"{base}/order/{args['order_id']}")
                )
            elif action == "place_market":
                return _tool_result(
                    await client.post(f"{base}/order/market", json=args)
                )
            elif action == "place_limit":
                return _tool_result(await client.post(f"{base}/order/limit", json=args))
            elif action == "place_stop":
                return _tool_result(await client.post(f"{base}/order/stop", json=args))
            elif action == "place_mit":
                return _tool_result(await client.post(f"{base}/order/mit", json=args))
            elif action == "modify":
                order_id = args.pop("order_id")
                return _tool_result(
                    await client.patch(f"{base}/order/{order_id}", json=args)
                )
            elif action == "cancel":
                return _tool_result(
                    await client.delete(f"{base}/order/{args['order_id']}")
                )
            elif action == "tag":
                order_id = args["order_id"]
                ext: dict = {}
                if args.get("client_id"):
                    ext["id"] = args["client_id"]
                if args.get("client_tag"):
                    ext["tag"] = args["client_tag"]
                if args.get("client_comment"):
                    ext["comment"] = args["client_comment"]
                body = {"clientExtensions": ext}
                return _tool_result(
                    await client.put(
                        f"{base}/order/{order_id}/client-extensions", json=body
                    )
                )

        # ── TRADE ────────────────────────────────────────────────────────────
        elif name == "trade":
            if action == "list":
                params = {
                    "state": args.get("state", "OPEN"),
                    "count": args.get("count", 50),
                }
                if args.get("instrument"):
                    params["instrument"] = args["instrument"]
                if args.get("ids"):
                    params["ids"] = args["ids"]  # CSV: "1,2,3"
                if args.get("before_id"):
                    params["beforeID"] = args["before_id"]  # pagination
                return _tool_result(await client.get(f"{base}/trades", params=params))
            elif action == "list_open":
                return _tool_result(await client.get(f"{base}/trades/open"))
            elif action == "get":
                return _tool_result(
                    await client.get(f"{base}/trade/{args['trade_id']}")
                )
            elif action == "close":
                trade_id = args["trade_id"]
                # OANDA PUT /trades/{id}/close expects units in JSON body, not query string
                units_val = args.get("units", "ALL")
                body = (
                    {"units": str(units_val)} if str(units_val).upper() != "ALL" else {}
                )
                return _tool_result(
                    await client.put(f"{base}/trade/{trade_id}/close", json=body)
                )
            elif action == "modify":
                trade_id = args.pop("trade_id")
                return _tool_result(
                    await client.patch(f"{base}/trade/{trade_id}", json=args)
                )
            elif action == "set_orders":
                trade_id = args.pop("trade_id")
                # Build clean OANDA body — the four dependent-order fields (GSLO only for enabled accounts)
                body = {}
                if "take_profit" in args:
                    val = args["take_profit"]
                    body["takeProfit"] = (
                        None
                        if val is None
                        else {"price": _price_str(val), "timeInForce": "GTC"}
                    )
                if "stop_loss" in args:
                    val = args["stop_loss"]
                    body["stopLoss"] = (
                        None
                        if val is None
                        else {"price": _price_str(val), "timeInForce": "GTC"}
                    )
                if "trailing_stop" in args:
                    val = args["trailing_stop"]
                    body["trailingStopLoss"] = (
                        None
                        if val is None
                        else {"distance": _price_str(val), "timeInForce": "GTC"}
                    )
                if "guaranteed_stop" in args:
                    val = args["guaranteed_stop"]
                    body["guaranteedStopLoss"] = (
                        None
                        if val is None
                        else {"price": _price_str(val), "timeInForce": "GTC"}
                    )
                return _tool_result(
                    await client.put(f"{base}/trade/{trade_id}/orders", json=body)
                )
            elif action == "tag":
                trade_id = args["trade_id"]
                ext = {}
                if args.get("client_id"):
                    ext["id"] = args["client_id"]
                if args.get("client_tag"):
                    ext["tag"] = args["client_tag"]
                if args.get("client_comment"):
                    ext["comment"] = args["client_comment"]
                body = {"clientExtensions": ext}
                return _tool_result(
                    await client.put(
                        f"{base}/trade/{trade_id}/client-extensions", json=body
                    )
                )

        # ── POSITION ─────────────────────────────────────────────────────────
        elif name == "position":
            if action == "list_all":
                return _tool_result(await client.get(f"{base}/positions"))
            elif action == "list_open":
                return _tool_result(await client.get(f"{base}/positions/open"))
            elif action == "get":
                return _tool_result(
                    await client.get(f"{base}/position/{args['instrument']}")
                )
            elif action == "close":
                instrument = args["instrument"]
                return _tool_result(
                    await client.post(
                        f"{base}/position/close/{instrument}",
                        json={"side": args.get("side", "both")},
                    )
                )

        # ── TRANSACTION ──────────────────────────────────────────────────────
        elif name == "transaction":
            if action == "list":
                count = int(args.get("count") or 50)
                meta_params: dict = {}
                if args.get("from_time"):
                    meta_params["from"] = args["from_time"]
                if args.get("to_time"):
                    meta_params["to"] = args["to_time"]
                if args.get("type"):
                    meta_params["type"] = args["type"]
                meta = _tool_result(
                    await client.get(f"{base}/transactions", params=meta_params)
                )
                last_id = int(meta.get("lastTransactionID", 0))
                from_id = max(1, last_id - count + 1)
                if meta.get("pages"):
                    first_page = meta["pages"][0]
                    last_page = meta["pages"][-1]
                    m_from = re.search(r"from=(\d+)", first_page)
                    m_to = re.search(r"to=(\d+)", last_page)
                    if m_from and m_to:
                        range_from = int(m_from.group(1))
                        range_to = int(m_to.group(1))
                        from_id = max(range_from, range_to - count + 1)
                        last_id = range_to
                range_params = {"from_id": str(from_id), "to_id": str(last_id)}
                if args.get("type"):
                    range_params["type"] = args["type"]
                return _tool_result(
                    await client.get(f"{base}/transactions/range", params=range_params)
                )
            elif action == "get":
                return _tool_result(
                    await client.get(f"{base}/transaction/{args['transaction_id']}")
                )
            elif action == "range":
                params = {"from_id": args["from_id"], "to_id": args["to_id"]}
                if args.get("type"):
                    params["type"] = args["type"]
                return _tool_result(
                    await client.get(f"{base}/transactions/range", params=params)
                )
            elif action == "since":
                return _tool_result(
                    await client.get(
                        f"{base}/transactions/since/{args['transaction_id']}"
                    )
                )

        return {"error": f"Unknown action: {name}.{action}"}


async def _handle_jsonrpc(message: dict, session_id: Optional[str]) -> Optional[dict]:
    """Processes a JSON-RPC message and returns the response."""
    method = message.get("method", "")
    msg_id = message.get("id")
    params = message.get("params", {})

    # initialize — initial handshake
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "serverInfo": {"name": "oanda-mcp-server", "version": __version__},
                "capabilities": {"tools": {"listChanged": False}},
            },
        }

    # initialized — notification, no response required
    elif method == "notifications/initialized":
        return None

    # tools/list — list of tools
    elif method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": MCP_TOOLS}}

    # tools/call — execute tool
    elif method == "tools/call":
        tool_name = params.get("name", "")
        arguments = params.get("arguments", {})
        try:
            result = await _execute_tool(tool_name, arguments)
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(result, indent=2)}],
                    "isError": False,
                },
            }
        except ToolError as e:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(
                                {"status": e.status_code, "error": e.body}, indent=2
                            ),
                        }
                    ],
                    "isError": True,
                },
            }
        except Exception as e:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [{"type": "text", "text": str(e)}],
                    "isError": True,
                },
            }

    # ping
    elif method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}

    # unknown method
    else:
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }


# ── MCP REST endpoints ─────────────────────────


@app.get("/mcp", tags=["MCP"])
async def mcp_info():
    """MCP server information."""
    return {
        "name": "oanda-mcp-server",
        "version": __version__,
        "environment": OANDA_ENVIRONMENT,
        "tools": len(MCP_TOOLS),
        "endpoints": {
            "sse": "/sse",
            "messages": "/messages",
            "tools": "/mcp/tools",
            "call": "/mcp/call",
        },
    }


@app.get("/mcp/tools", tags=["MCP"])
async def mcp_list_tools():
    return {"tools": MCP_TOOLS}


class McpCallRequest(BaseModel):
    name: str = Field(...)
    arguments: dict = Field(default={})


@app.post("/mcp/call", tags=["MCP"])
async def mcp_call_tool(req: McpCallRequest):
    try:
        result = await _execute_tool(req.name, req.arguments)
        return {"tool": req.name, "result": result, "isError": False}
    except ToolError as e:
        return {
            "tool": req.name,
            "result": {"status": e.status_code, "error": e.body},
            "isError": True,
        }
    except Exception as e:
        return {"tool": req.name, "result": {"error": str(e)}, "isError": True}


# ── SSE endpoint — GET /sse ────────────────────
# Claude Desktop connects here. Server sends
# an "endpoint" event with URL where Claude should
# post its JSON-RPC messages.


@app.get("/sse", tags=["MCP"])
async def mcp_sse(request: Request):
    """SSE endpoint for Claude Desktop (MCP protocol)."""
    if len(mcp_queues) >= MAX_MCP_SESSIONS:
        raise HTTPException(
            status_code=503,
            detail={
                "errorCode": "TOO_MANY_SESSIONS",
                "errorMessage": "Too many open MCP sessions",
            },
        )
    session_id = str(uuid.uuid4())
    q: asyncio.Queue = asyncio.Queue(maxsize=1000)
    mcp_queues[session_id] = q
    logger.info(f"MCP SSE connected: session={session_id}")

    async def event_stream():
        try:
            # Mandatory event: tell Claude where to post messages
            yield f"event: endpoint\ndata: /messages?session_id={session_id}\n\n"

            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield f"data: {json.dumps(msg)}\n\n"
                except asyncio.TimeoutError:
                    # Heartbeat to keep connection alive
                    yield f": heartbeat\n\n"
        finally:
            mcp_queues.pop(session_id, None)
            logger.info(f"MCP SSE disconnected: session={session_id}")

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


# ── Messages endpoint — POST /messages ────────
# Claude Desktop posts its JSON-RPC messages here.
# Server processes and sends response via SSE.


@app.post("/messages", tags=["MCP"])
async def mcp_messages(request: Request, session_id: Optional[str] = None):
    """Receives JSON-RPC messages from Claude Desktop and responds via SSE."""
    try:
        body = await request.json()
    except Exception:
        return JSONResponse(status_code=400, content={"error": "Invalid JSON"})

    logger.info(f"MCP message session={session_id}: {body.get('method','?')}")

    response = await _handle_jsonrpc(body, session_id)

    # If active SSE session, send response via that channel
    if session_id and session_id in mcp_queues and response:
        await mcp_queues[session_id].put(response)
        return JSONResponse(status_code=202, content={"status": "accepted"})

    # No SSE session, respond directly (fallback mode)
    if response:
        return JSONResponse(content=response)
    return JSONResponse(status_code=202, content={"status": "ok"})


# ── Skip middleware for MCP endpoints ─────────
SKIP_LOG_PATHS.update({"/mcp", "/mcp/tools", "/sse", "/messages"})


def main() -> None:
    """Start the server, refusing unsafe security settings."""
    import signal
    import sys

    try:
        check_startup(HOST, OANDA_ENVIRONMENT, get_api_key())
    except ConfigurationError as exc:
        logger.error(str(exc))
        sys.exit(2)
    if not get_api_key():
        logger.warning(
            "No OANDA_MCP_API_KEY set: API open to anyone on this machine (practice only)."
        )

    port = int(os.getenv("PORT", 8000))
    logger.info(f"Starting server on {HOST}:{port}")

    config = uvicorn.Config(
        app,
        host=HOST,
        port=port,
        lifespan="on",
        access_log=False,
    )
    server = uvicorn.Server(config)

    def signal_handler(sig, frame):
        logger.info("Signal received, shutting down gracefully...")
        server.should_exit = True

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    try:
        asyncio.run(server.serve())
    except KeyboardInterrupt:
        logger.info("Server stopped")
        sys.exit(0)


if __name__ == "__main__":
    main()
