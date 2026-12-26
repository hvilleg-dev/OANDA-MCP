# Servidor OANDA MCP

**Servidor Model Context Protocol (MCP) y API REST para la OANDA v20 Trading API, con un dashboard web incluido.**

[![CI](https://github.com/hvilleg-dev/OANDA-MCP/actions/workflows/ci.yml/badge.svg)](https://github.com/hvilleg-dev/OANDA-MCP/actions/workflows/ci.yml)
[![Licencia: GPL v3](https://img.shields.io/badge/Licencia-GPLv3-blue.svg)](https://www.gnu.org/licenses/gpl-3.0)
![Versión](https://img.shields.io/badge/versión-v4.2.0-brightgreen)
![Python](https://img.shields.io/badge/python-3.11-blue)

**[English Documentation](./README.md)**

![Dashboard de OANDA MCP — Resumen](docs/images/dashboard-overview.png)

---

## Descripción general

OANDA MCP Server conecta a Claude (o cualquier cliente MCP) y a tus propios scripts con una cuenta de OANDA. Levanta un servidor FastAPI que ofrece:

- **7 herramientas MCP con 37 acciones** para Claude Desktop, por SSE + JSON-RPC (`/sse`, `/messages`)
- **Más de 50 endpoints REST** de cuenta, datos de mercado, precios, órdenes, trades, posiciones y transacciones, documentados con OpenAPI (Swagger UI y ReDoc)
- **Un dashboard web** en `/dashboard` con datos de la cuenta en vivo, trades abiertos, posiciones, precios en tiempo real, panel del circuit breaker y (con PostgreSQL) los registros de auditoría
- **Resiliencia**: circuit breaker, límite de peticiones por endpoint y validación de datos antes de que cualquier llamada llegue a OANDA
- **Registro de auditoría opcional en PostgreSQL** de peticiones, órdenes, trades y errores

> ⚠️ Empieza con `OANDA_ENVIRONMENT=practice`. Con `live` las órdenes se ejecutan con dinero real.

---

## Dashboard

El mismo servidor sirve el dashboard en `http://localhost:8000/dashboard`. Se actualiza cada 30 segundos, y la pestaña Prices recibe los precios en vivo.

Las capturas de abajo se generaron automáticamente con **datos simulados** (ver [Regenerar las capturas](#regenerar-las-capturas)). No contienen datos de ninguna cuenta real.

| Pestaña | Qué muestra | Necesita base de datos |
|---------|-------------|:----------------------:|
| **Overview** | Barra de cuenta (balance, NAV, P&L, margen), contadores de auditoría, panel del circuit breaker, posiciones abiertas, últimas órdenes y errores | Solo contadores, órdenes y errores |
| **Trades → Open on OANDA** | Trades abiertos en vivo con entrada, P&L no realizado, SL, TP y trailing stop | No |
| **Trades → Closed (DB)** | Trades cerrados y P&L realizado según el registro de auditoría | Sí |
| **Orders** | Registro de órdenes con tipo, unidades, SL/TP y estado, filtrable por instrumento | Sí |
| **Errors** | Registro de errores con código HTTP, mensaje y motivo de rechazo de OANDA | Sí |
| **Requests** | Cada petición HTTP con método, ruta, estado y latencia | Sí |
| **Account** | Detalle completo de la cuenta en OANDA | No |
| **Prices** | Precios bid/ask en tiempo real (SSE) de divisas, metales, energía e índices | No |

Cada fila tiene un botón `{ }` que abre la respuesta original de OANDA.

### Trades

| Abiertos en OANDA | Cerrados (DB) |
|---|---|
| ![Trades abiertos](docs/images/dashboard-trades-open.png) | ![Trades cerrados](docs/images/dashboard-trades-closed.png) |

### Órdenes y errores

| Órdenes | Errores |
|---|---|
| ![Registro de órdenes](docs/images/dashboard-orders.png) | ![Registro de errores](docs/images/dashboard-errors.png) |

### Peticiones y cuenta

| Peticiones | Cuenta |
|---|---|
| ![Registro de peticiones](docs/images/dashboard-requests.png) | ![Detalle de la cuenta](docs/images/dashboard-account.png) |

### Precios en tiempo real

![Precios en tiempo real](docs/images/dashboard-prices.png)

### Regenerar las capturas

`scripts/dashboard_demo.py` sirve `dashboard.html` con datos simulados (sin credenciales de OANDA, sin base de datos y sin conectarse a OANDA). `scripts/capture_dashboard.py` lo inicia, abre cada pestaña en Chromium sin interfaz con Playwright y guarda los PNG en `docs/images/`.

```bash
pip install playwright
playwright install chromium
python scripts/capture_dashboard.py
```

Para ver la demo tú mismo: `python scripts/dashboard_demo.py` y abre `http://127.0.0.1:8765/dashboard`.

---

## Inicio rápido

### Opción 1: Python

```bash
python -m venv venv
# Windows: venv\Scripts\activate
# macOS/Linux: source venv/bin/activate

cp .env.example .env      # luego completa tus credenciales de OANDA
pip install -r requirements.txt
python server.py
```

El servidor escucha en el puerto `8000` (se cambia con `PORT`).

### Opción 2: Docker

```bash
docker build -t oanda-mcp .
docker run -p 8000:8000 --env-file .env oanda-mcp
```

### Opción 3: Docker Compose (servidor + PostgreSQL)

```bash
docker-compose up
```

Compose levanta PostgreSQL 16 y conecta el servidor a esa base, así funcionan todas las pestañas del dashboard.

### Accesos

| Herramienta | URL | Formato |
|-------------|-----|---------|
| **Dashboard** | http://localhost:8000/dashboard | Página web |
| **Swagger UI** | http://localhost:8000/docs | Documentación interactiva |
| **ReDoc** | http://localhost:8000/redoc | Documentación de la API |
| **Especificación OpenAPI** | http://localhost:8000/openapi.json | JSON |
| **Health** | http://localhost:8000/health | JSON (estado de OANDA, base de datos y circuit breaker) |
| **Métricas** | http://localhost:8000/metrics | JSON (estadísticas en memoria) |

Consulta [GETTING_STARTED.md](GETTING_STARTED.md) para una guía paso a paso.

---

## Conectar con Claude Desktop

Agrega el servidor a la configuración MCP de Claude Desktop:

```json
{
  "mcpServers": {
    "oanda": {
      "url": "http://localhost:8000/sse"
    }
  }
}
```

Reinicia Claude Desktop y aparecerán las 7 herramientas de OANDA. Luego puedes pedir, por ejemplo: *"¿Cuál es el balance de mi cuenta y el precio actual de EUR/USD?"*.

---

## Herramientas MCP

7 herramientas, 37 acciones. Cada herramienta recibe un argumento `action`. Los parámetros completos están en [MCP_TOOLS_REFERENCE.md](MCP_TOOLS_REFERENCE.md), o con `GET /mcp/tools`.

| Herramienta | Acciones |
|-------------|----------|
| `account` | `get`, `summary`, `instruments`, `changes`, `configure` |
| `instrument` | `candles`, `candles_account`, `orderbook`, `positionbook` |
| `pricing` | `get_price`, `get_prices`, `latest_candles` |
| `order` | `list`, `pending`, `get`, `place_market`, `place_limit`, `place_stop`, `place_mit`, `modify`, `cancel`, `tag` |
| `trade` | `list`, `list_open`, `get`, `close`, `modify`, `set_orders`, `tag` |
| `position` | `list_all`, `list_open`, `get`, `close` |
| `transaction` | `list`, `get`, `range`, `since` |

También puedes llamar una herramienta por HTTP:

```bash
curl -X POST http://localhost:8000/mcp/call \
  -H "Content-Type: application/json" \
  -d '{"name": "account", "arguments": {"action": "summary"}}'
```

---

## Endpoints de la API REST

<details>
<summary><b>Ver todos los endpoints</b></summary>

### Salud y monitoreo
- `GET /` — Verificación básica
- `GET /health` — Estado de OANDA, base de datos y circuit breaker
- `GET /metrics` — Métricas de logging y rendimiento
- `GET /db-stats` — Estadísticas del pool y la caché de la base de datos

### Cuenta
- `GET /account` — Detalle completo de la cuenta
- `GET /account/summary` — Resumen
- `GET /account/instruments` — Instrumentos disponibles
- `GET /account/changes` — Cambios desde un ID de transacción
- `PATCH /account/configuration` — Cambiar alias o tasa de margen

### Instrumentos (datos de mercado)
- `GET /instruments/{instrument}/candles` — Velas OHLCV históricas
- `GET /instruments/{instrument}/candles/account` — Última vela con VWAP ponderado por unidades
- `GET /instruments/{instrument}/orderbook` — Libro de órdenes
- `GET /instruments/{instrument}/positionbook` — Libro de posiciones
- `GET /historical/{instrument}` — Atajo de velas diarias (bid, mid y ask)

### Precios
- `GET /price/{instrument}` — Bid/ask actual
- `GET /pricing` — Precios de varios instrumentos
- `GET /pricing/latest-candles` — Últimas velas de varios instrumentos
- `GET /pricing/stream` — Precios en tiempo real (SSE)

### Órdenes
- `GET /orders` — Listar órdenes
- `GET /orders/pending` — Órdenes pendientes
- `GET /order/{order_id}` — Detalle de una orden
- `POST /order/market` — Orden a mercado
- `POST /order/limit` — Orden límite
- `POST /order/stop` — Orden stop
- `POST /order/mit` — Orden market-if-touched
- `PATCH /order/{order_id}` — Modificar orden
- `PUT /order/{order_id}/client-extensions` — Etiquetar orden
- `DELETE /order/{order_id}` — Cancelar orden

### Trades
- `GET /trades` — Listar trades
- `GET /trades/open` — Trades abiertos
- `GET /trade/{trade_id}` — Detalle de un trade
- `PATCH /trade/{trade_id}` — Modificar stop loss / take profit
- `PUT /trade/{trade_id}/orders` — Órdenes asociadas (SL, TP, trailing stop)
- `PUT /trade/{trade_id}/client-extensions` — Etiquetar trade
- `PUT /trade/{trade_id}/close` — Cerrar trade (total o parcial)

### Posiciones
- `GET /positions` — Todas las posiciones
- `GET /positions/open` — Posiciones abiertas
- `GET /position/{instrument}` — Detalle de una posición
- `POST /position/close/{instrument}` — Cerrar posición

### Transacciones
- `GET /transactions` — Historial de transacciones
- `GET /transaction/{transaction_id}` — Detalle de una transacción
- `GET /transactions/range` — Transacciones en un rango de IDs
- `GET /transactions/since/{transaction_id}` — Transacciones desde un ID

### Registro de auditoría (requiere PostgreSQL)
- `GET /db/requests`, `GET /db/orders`, `GET /db/trades`, `GET /db/errors`, `GET /db/stats`

### Dashboard y MCP
- `GET /dashboard` — Dashboard web
- `GET /mcp` — Información del servidor MCP
- `GET /mcp/tools` — Lista de herramientas con sus esquemas
- `POST /mcp/call` — Llamada directa a una herramienta
- `GET /sse` — Endpoint SSE para Claude Desktop
- `POST /messages` — Endpoint JSON-RPC para Claude Desktop

</details>

---

## Configuración

Copia `.env.example` a `.env` y completa tus valores. Nunca subas `.env` al repositorio.

| Variable | Requerida | Por defecto | Descripción |
|----------|:---------:|-------------|-------------|
| `OANDA_API_KEY` | Sí | — | Token de la API de OANDA |
| `OANDA_ACCOUNT_ID` | Sí | — | ID de la cuenta de OANDA |
| `OANDA_ENVIRONMENT` | No | `practice` | `practice` (dinero de prueba) o `live` (dinero real) |
| `PORT` | No | `8000` | Puerto HTTP |
| `DATABASE_URL` | No | vacío en `.env.example` | Cadena de conexión a PostgreSQL; déjala vacía para trabajar sin registro de auditoría |
| `SKIP_DB_INIT` | No | `false` | Omitir la inicialización de la base de datos |
| `USE_OPTIMIZED_POOL` | No | `false` | Usar el pool optimizado con caché de consultas |
| `DB_POOL_MIN_SIZE` / `DB_POOL_MAX_SIZE` | No | `5` / `20` | Tamaño del pool de conexiones |
| `DB_CACHE_ENABLED` | No | `true` | Caché de resultados de consultas |
| `CIRCUIT_BREAKER_THRESHOLD` | No | `5` | Fallos seguidos antes de que se abra el circuit breaker |
| `CIRCUIT_BREAKER_TIMEOUT` | No | `60` | Segundos que queda abierto antes de volver a probar |
| `CIRCUIT_BREAKER_BACKOFF_MULTIPLIER` | No | `100` | Multiplicador de espera cuando se abre varias veces |
| `LOG_LEVEL` | No | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `ENABLE_JSON_LOGGING` | No | `true` | Logs estructurados en JSON |

### Con o sin base de datos

- **Sin base de datos** (`DATABASE_URL` vacía): funcionan las operaciones, las herramientas MCP y las pestañas en vivo del dashboard (trades abiertos, cuenta, precios, posiciones). Las pestañas de auditoría indican que la base de datos no está disponible. Ver [DASHBOARD_ISSUE.md](DASHBOARD_ISSUE.md).
- **Con PostgreSQL** (por ejemplo con `docker-compose up`): se registra cada petición, orden, trade y error, y funcionan todas las pestañas.

---

## Arquitectura

- **FastAPI** + **uvicorn** — servidor HTTP asíncrono (`server.py`)
- **oandapyV20** — cliente de OANDA REST v20
- **asyncpg** + **PostgreSQL** — registro de auditoría opcional
- **SSE + JSON-RPC** — transporte MCP para Claude Desktop

```
Cliente / Claude ─▶ Validador ─▶ Límite de peticiones ─▶ Circuit breaker ─▶ OANDA v20 API
                    (HTTP 422)   (X-RateLimit-*)         (HTTP 503 si OPEN)
                                         │
                                         └─▶ Registro de auditoría en PostgreSQL (opcional)
```

### Resiliencia
- **Circuit breaker** (`circuit_breaker.py`): CLOSED → OPEN → HALF_OPEN → CLOSED, seguro entre hilos, con estado visible en `/health`, `/metrics` y el dashboard
- **Límite de peticiones** (`rate_limiter.py`): token bucket por cliente y endpoint, cabeceras `X-RateLimit-*`
- **Validación** (`validators.py`): instrumentos, fechas RFC3339, parámetros de velas, órdenes, trades y precios se revisan antes de llamar a OANDA, con HTTP 422 y un mensaje claro
- **Logging** (`src/logging_service.py`): logs JSON con IDs de correlación y métricas de latencia por endpoint
- **Optimización de base de datos** (`src/db_optimizer.py`): pool de conexiones, caché de consultas y detección de consultas lentas

### Estructura del proyecto

```
├── server.py               App FastAPI: endpoints REST, herramientas MCP, ruta del dashboard
├── dashboard.html          Dashboard web (un solo archivo)
├── circuit_breaker.py      Circuit breaker
├── rate_limiter.py         Límite de peticiones (token bucket)
├── validators.py           Validación de datos
├── src/                    Servicio de logging, optimizador de base de datos
├── tests/                  Pruebas con pytest
├── scripts/                Servidor demo del dashboard y script de capturas
├── docs/images/            Capturas del dashboard
├── Dockerfile, docker-compose.yml
└── *.md                    Guías y material de referencia de OANDA v20
```

---

## Pruebas

```bash
pip install -r requirements-dev.txt
pytest tests/ -v
pytest tests/ --cov=src --cov-report=term
```

La carpeta `tests/` tiene unos 390 casos de prueba que cubren validadores, límite de peticiones, circuit breaker, logging, base de datos, documentación y cada grupo de endpoints (las llamadas a OANDA están simuladas). La CI ejecuta Black, mypy, pytest con cobertura y `pip-audit` en cada push a `main`.

---

## Documentación

- [GETTING_STARTED.md](GETTING_STARTED.md) — Instalación paso a paso
- [MCP_TOOLS_REFERENCE.md](MCP_TOOLS_REFERENCE.md) — Cada acción de las herramientas y sus parámetros
- [DASHBOARD_ISSUE.md](DASHBOARD_ISSUE.md) — El dashboard con y sin base de datos
- [OANDA_REST_V20_Agent_Manual.md](OANDA_REST_V20_Agent_Manual.md) y [OANDA_REST_V20_Reference_Dataset.md](OANDA_REST_V20_Reference_Dataset.md) — Referencia de OANDA v20
- [CHANGELOG.md](CHANGELOG.md) — Historial de versiones

---

## Seguridad

- Las API keys, tokens y cuerpos sensibles de las peticiones se ocultan en los logs
- Validación de datos en todos los endpoints y límite de peticiones contra abusos
- Consultas SQL parametrizadas en el registro de auditoría
- Si expones el servidor fuera de tu equipo, ponle delante un proxy inverso con HTTPS

---

## Versión

- **Versión actual:** 4.2.0 (4 de noviembre de 2026) — ver [CHANGELOG.md](CHANGELOG.md)
- **Licencia:** GNU General Public License v3.0

Este proyecto es software libre: puedes redistribuirlo y/o modificarlo bajo los términos de la Licencia Pública General GNU publicada por la Free Software Foundation, ya sea la versión 3 de la Licencia o (a tu elección) cualquier versión posterior.

## Soporte

- **Issues:** [Reportar un error](https://github.com/hvilleg-dev/OANDA-MCP/issues)
- **Documentación interactiva:** `/docs` con el servidor en marcha
- **Versiones:** [GitHub Releases](https://github.com/hvilleg-dev/OANDA-MCP/releases)
