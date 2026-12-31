# Servidor OANDA MCP

**Servidor Model Context Protocol (MCP) y API REST para la OANDA v20 Trading API, con dashboard web incluido y controles de riesgo en el servidor.**

[![CI](https://github.com/hvilleg-dev/OANDA-MCP/actions/workflows/ci.yml/badge.svg)](https://github.com/hvilleg-dev/OANDA-MCP/actions/workflows/ci.yml)
[![Licencia: GPL v3](https://img.shields.io/badge/Licencia-GPLv3-blue.svg)](LICENSE)
![Versión](https://img.shields.io/badge/versión-v5.0.0-brightgreen)
![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue)

**[English Documentation](./README.md)**

![Dashboard de OANDA MCP — Resumen](docs/images/dashboard-overview.png)

---

## Descripción general

OANDA MCP Server conecta a Claude (o cualquier cliente MCP) y a tus propios scripts con una cuenta de OANDA. Levanta un servidor FastAPI que ofrece:

- **7 herramientas MCP con 37 acciones** para Claude, por SSE + JSON-RPC (`/sse`, `/messages`)
- **Más de 50 endpoints REST** de cuenta, datos de mercado, precios, órdenes, trades, posiciones y transacciones, documentados con OpenAPI (Swagger UI y ReDoc)
- **Un dashboard web** en `/dashboard` con datos de la cuenta en vivo, trades abiertos, posiciones, precios en tiempo real, panel del circuit breaker y (con PostgreSQL) los registros de auditoría
- **Control de acceso**: una clave para cada cliente, y por defecto el servidor solo escucha en tu propia máquina
- **Controles de riesgo** en cada orden nueva: interruptor de parada, cuentas reales en solo lectura hasta que lo actives, tamaño máximo de orden, lista de instrumentos permitidos y límite de órdenes por minuto
- **Resiliencia**: circuit breaker, límite de peticiones por cliente, validación de datos y protección contra órdenes duplicadas
- **Registro de auditoría opcional en PostgreSQL** de peticiones, órdenes, trades y errores

### Cómo funciona

```mermaid
graph LR
    C["Claude o cualquier cliente MCP"] -- "SSE + JSON-RPC" --> S
    P["Tus scripts"] -- "REST + API key" --> S
    D["Navegador: /dashboard"] --> S
    subgraph S["OANDA MCP Server (FastAPI)"]
      A["Clave de API y límite"] --> R["Controles de riesgo"] --> B["Circuit breaker"]
    end
    B --> O["OANDA v20 API (práctica o real)"]
    S -. opcional .-> DB[("Auditoría en PostgreSQL")]
```

> ⚠️ Empieza con `OANDA_ENVIRONMENT=practice`. Una cuenta real queda en solo lectura hasta que pongas `ALLOW_LIVE_TRADING=true`.

---

## Skill para agentes (agensi.io)

Hay una skill lista para usar que enseña a Claude y a otros agentes a instalar, configurar y usar este servidor. Está disponible en agensi.io:

**[Descargar la skill de OANDA MCP en agensi.io](https://www.agensi.io/skills/oanda-mcp)**

La skill se distribuye solo por agensi.io y no forma parte de este repositorio. Cuando un cambio aquí afecta cómo se instala, configura o usa el servidor, la skill también se actualiza en agensi.io.

---

## Inicio rápido

### 1. Configurar

```bash
git clone https://github.com/hvilleg-dev/OANDA-MCP.git
cd OANDA-MCP
cp .env.example .env
```

Completa `.env`:

```bash
OANDA_API_KEY=<tu token de OANDA>
OANDA_ACCOUNT_ID=<el ID de tu cuenta>
OANDA_ENVIRONMENT=practice
OANDA_MCP_API_KEY=<genérala: python -c "import secrets; print(secrets.token_urlsafe(32))">
```

### 2. Ejecutar

**Python (3.11 o superior)**

```bash
python -m venv venv
# Windows: venv\Scripts\activate
# macOS/Linux: source venv/bin/activate
pip install -r requirements.txt
python -m oanda_mcp          # o: python server.py
```

**Docker Compose (servidor + registro de auditoría en PostgreSQL)**: pon también `POSTGRES_PASSWORD` en `.env`:

```bash
docker compose up -d
```

El servidor queda en `http://localhost:8000`, accesible solo desde tu máquina.

### 3. Abrir

| Herramienta | URL | ¿Necesita la clave? |
|-------------|-----|:-------------------:|
| **Dashboard** | http://localhost:8000/dashboard | La página la pide |
| **Swagger UI** | http://localhost:8000/docs | No (para leer) |
| **ReDoc** | http://localhost:8000/redoc | No |
| **Health** | http://localhost:8000/health | No |
| **Todo lo demás** | REST, MCP, métricas, auditoría | Sí: `Authorization: Bearer <OANDA_MCP_API_KEY>` |

Guía paso a paso: [docs/GETTING_STARTED.md](docs/GETTING_STARTED.md).

---

## Conectar con Claude Desktop

Claude Desktop llega a este servidor HTTP mediante [`mcp-remote`](https://www.npmjs.com/package/mcp-remote) (requiere Node.js). Agrega a `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "oanda": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "http://localhost:8000/sse", "--header", "Authorization:${OANDA_AUTH}"],
      "env": { "OANDA_AUTH": "Bearer <tu OANDA_MCP_API_KEY>" }
    }
  }
}
```

Reinicia Claude Desktop y aparecerán las 7 herramientas de OANDA. Luego puedes pedir, por ejemplo: *"¿Cuál es el balance de mi cuenta y el precio actual de EUR/USD?"*. Otros clientes MCP con soporte SSE se conectan a `http://localhost:8000/sse` con la misma cabecera.

---

## Seguridad y controles de riesgo

| Control | Variable | Por defecto |
|---------|----------|-------------|
| Clave para cada cliente | `OANDA_MCP_API_KEY` | Obligatoria en cuenta real, Docker y direcciones de red |
| Dirección donde escucha | `HOST` | `127.0.0.1` (solo esta máquina) |
| Acceso desde otros sitios web | `CORS_ORIGINS` | Desactivado |
| Interruptor de órdenes nuevas | `TRADING_ENABLED` | `true` |
| La cuenta real puede enviar órdenes | `ALLOW_LIVE_TRADING` | `false` (solo lectura) |
| Orden más grande | `MAX_UNITS_PER_ORDER` | `100000` unidades |
| Instrumentos permitidos | `ALLOWED_INSTRUMENTS` | Todos |
| Órdenes nuevas por minuto | `MAX_ORDERS_PER_MINUTE` | `10` |

- Una orden rechazada devuelve HTTP 403 con un `errorCode` que indica el límite, y nunca llega a OANDA.
- Cerrar trades y posiciones, cancelar órdenes y cambiar stop loss nunca se bloquea, ni siquiera con el circuit breaker abierto.
- Cada orden lleva un identificador de cliente. Si OANDA no responde a tiempo, el servidor busca la orden en vez de dejar que un reintento cree un duplicado.
- El dashboard escapa todos los datos y se sirve con una Content-Security-Policy.

---

## Dashboard

El dashboard se actualiza cada 30 segundos, y la pestaña Prices recibe los precios en vivo. Las capturas de abajo se generaron automáticamente con **datos simulados**; no contienen datos de ninguna cuenta real. Detalles: [docs/DASHBOARD.md](docs/DASHBOARD.md).

| Pestaña | Qué muestra | Necesita base de datos |
|---------|-------------|:----------------------:|
| **Overview** | Barra de cuenta, contadores de auditoría, panel del circuit breaker, posiciones abiertas, últimas órdenes y errores | Solo contadores, órdenes y errores |
| **Trades → Open on OANDA** | Trades abiertos en vivo con entrada, P&L no realizado, SL, TP y trailing stop | No |
| **Trades → Closed (DB)** | Trades cerrados y P&L realizado | Sí |
| **Orders** | Registro de órdenes, filtrable por instrumento | Sí |
| **Errors** | Registro de errores con código HTTP, mensaje y motivo de rechazo de OANDA | Sí |
| **Requests** | Cada petición HTTP con método, ruta, estado y latencia | Sí |
| **Account** | Detalle completo de la cuenta en OANDA | No |
| **Prices** | Precios bid/ask en tiempo real de divisas, metales, energía e índices | No |

| Trades abiertos | Trades cerrados |
|---|---|
| ![Trades abiertos](docs/images/dashboard-trades-open.png) | ![Trades cerrados](docs/images/dashboard-trades-closed.png) |

| Órdenes | Errores |
|---|---|
| ![Registro de órdenes](docs/images/dashboard-orders.png) | ![Registro de errores](docs/images/dashboard-errors.png) |

| Peticiones | Cuenta |
|---|---|
| ![Registro de peticiones](docs/images/dashboard-requests.png) | ![Detalle de la cuenta](docs/images/dashboard-account.png) |

![Precios en tiempo real](docs/images/dashboard-prices.png)

Para regenerar las capturas: `pip install playwright && playwright install chromium && python scripts/capture_dashboard.py`.

---

## Herramientas MCP

7 herramientas, 37 acciones. Cada herramienta recibe un argumento `action`. Parámetros completos: [docs/MCP_TOOLS_REFERENCE.md](docs/MCP_TOOLS_REFERENCE.md), o con `GET /mcp/tools`.

| Herramienta | Acciones |
|-------------|----------|
| `account` | `get`, `summary`, `instruments`, `changes`, `configure` |
| `instrument` | `candles`, `candles_account`, `orderbook`, `positionbook` |
| `pricing` | `get_price`, `get_prices`, `latest_candles` |
| `order` | `list`, `pending`, `get`, `place_market`, `place_limit`, `place_stop`, `place_mit`, `modify`, `cancel`, `tag` |
| `trade` | `list`, `list_open`, `get`, `close`, `modify`, `set_orders`, `tag` |
| `position` | `list_all`, `list_open`, `get`, `close` |
| `transaction` | `list`, `get`, `range`, `since` |

Las llamadas que fallan (incluida una orden rechazada) vuelven con `isError: true` y el código HTTP. También puedes llamar una herramienta por HTTP:

```bash
curl -X POST http://localhost:8000/mcp/call \
  -H "Authorization: Bearer $OANDA_MCP_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"name": "account", "arguments": {"action": "summary"}}'
```

---

## Endpoints de la API REST

<details>
<summary><b>Ver todos los endpoints</b></summary>

### Salud y monitoreo
- `GET /` — Estado básico (público)
- `GET /health` — Estado de OANDA, base de datos, circuit breaker y límites de riesgo (público)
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
- `GET /pricing/stream` — Precios en tiempo real (SSE; acepta `?api_key=`)

### Órdenes (las nuevas pasan por los controles de riesgo)
- `GET /orders` — Listar órdenes
- `GET /orders/pending` — Órdenes pendientes
- `GET /order/{order_id}` — Detalle de una orden (también acepta `@<clientOrderID>`)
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
- `POST /position/close/{instrument}` — Cerrar posición (toda, o `units` de un lado)

### Transacciones
- `GET /transactions` — Historial de transacciones
- `GET /transaction/{transaction_id}` — Detalle de una transacción
- `GET /transactions/range` — Transacciones en un rango de IDs
- `GET /transactions/since/{transaction_id}` — Transacciones desde un ID

### Registro de auditoría (requiere PostgreSQL)
- `GET /db/requests`, `GET /db/orders`, `GET /db/trades`, `GET /db/errors`, `GET /db/stats`

### Dashboard y MCP
- `GET /dashboard` — Dashboard web (página pública; sus llamadas de datos necesitan la clave)
- `GET /mcp` — Información del servidor MCP
- `GET /mcp/tools` — Lista de herramientas con sus esquemas
- `POST /mcp/call` — Llamada directa a una herramienta
- `GET /sse` — Endpoint SSE para clientes MCP (acepta `?api_key=`)
- `POST /messages` — Endpoint JSON-RPC para clientes MCP

</details>

---

## Configuración

Copia `.env.example` a `.env`. Ese archivo lista, con comentarios, todas las variables que lee el servidor. Nunca subas `.env` al repositorio.

| Variable | Por defecto | Descripción |
|----------|-------------|-------------|
| `OANDA_API_KEY` | — (obligatoria) | Token de la API de OANDA |
| `OANDA_ACCOUNT_ID` | — (obligatoria) | ID de la cuenta de OANDA |
| `OANDA_ENVIRONMENT` | `practice` | `practice` o `live` |
| `OANDA_MCP_API_KEY` | vacía | Clave que los clientes envían a este servidor (16 caracteres o más) |
| `HOST` / `PORT` | `127.0.0.1` / `8000` | Dirección donde escucha |
| `ALLOW_UNAUTHENTICATED` | `false` | Solo práctica: permitir una dirección de red sin clave |
| `CORS_ORIGINS` | vacía | Orígenes web de confianza, separados por comas |
| `TRADING_ENABLED`, `ALLOW_LIVE_TRADING`, `MAX_UNITS_PER_ORDER`, `ALLOWED_INSTRUMENTS`, `MAX_ORDERS_PER_MINUTE` | ver arriba | Controles de riesgo |
| `REQUEST_TIMEOUT` | `30` | Segundos de espera a OANDA |
| `CIRCUIT_BREAKER_THRESHOLD` / `CIRCUIT_BREAKER_TIMEOUT` | `5` / `60` | Fallos antes de pausar y segundos de pausa |
| `DATABASE_URL` | vacía | PostgreSQL para la auditoría; vacía = sin base de datos |
| `POSTGRES_PASSWORD` | — | Contraseña de la base de datos de Docker Compose |
| `USE_OPTIMIZED_POOL`, `DB_POOL_MIN_SIZE`, `DB_POOL_MAX_SIZE`, `DB_CACHE_ENABLED`, `SKIP_DB_INIT` | | Ajustes de la base de datos |
| `LOG_LEVEL` / `ENABLE_JSON_LOGGING` | `INFO` / `true` | Logs |
| `MAX_MCP_SESSIONS` | `20` | Sesiones MCP SSE simultáneas |

---

## Estructura del proyecto

```
OANDA-MCP/
├── oanda_mcp/                 Paquete de la aplicación
│   ├── server.py              App FastAPI: endpoints REST, herramientas MCP, ruta del dashboard
│   ├── security.py            Clave de acceso, chequeos al arrancar, cabeceras de seguridad, CORS
│   ├── risk.py                Controles de riesgo para órdenes nuevas
│   ├── circuit_breaker.py     Circuit breaker para las llamadas a OANDA
│   ├── rate_limiter.py        Límite de peticiones por cliente (token bucket)
│   ├── validators.py          Validación de datos
│   ├── logging_service.py     Logs estructurados y métricas
│   ├── db_optimizer.py        Pool de PostgreSQL y caché de consultas
│   └── static/dashboard.html  Dashboard web
├── server.py                  Lanzador (igual que python -m oanda_mcp)
├── tests/                     Pruebas con pytest
├── scripts/                   Servidor demo del dashboard y script de capturas
├── docs/                      Guías, capturas del dashboard, referencia de OANDA v20
├── .env.example               Toda la configuración, comentada
├── Dockerfile, docker-compose.yml
├── requirements.txt           Dependencias de ejecución
└── requirements-dev.txt       Herramientas de pruebas y calidad
```

Por dónde empezar: **usuarios**, [docs/GETTING_STARTED.md](docs/GETTING_STARTED.md) y `.env.example`; **desarrolladores**, `oanda_mcp/server.py` y después `security.py` y `risk.py`.

---

## Desarrollo

```bash
pip install -r requirements-dev.txt
pytest tests                      # 412 pruebas; OANDA siempre está simulado
pytest tests --cov                # cobertura del paquete oanda_mcp
black --check oanda_mcp server.py tests scripts
mypy
pip-audit -r requirements.txt
```

La CI ejecuta todo esto en Python 3.11, 3.12 y 3.13 en cada push a `main` y en cada pull request, y también corre las pruebas en Windows y macOS. Dependabot propone actualizaciones de dependencias cada semana.

---

## Documentación

- [docs/GETTING_STARTED.md](docs/GETTING_STARTED.md) — Instalación paso a paso, Claude Desktop, lista para cuenta real, solución de problemas
- [docs/MCP_TOOLS_REFERENCE.md](docs/MCP_TOOLS_REFERENCE.md) — Cada acción de las herramientas y sus parámetros
- [docs/DASHBOARD.md](docs/DASHBOARD.md) — Pestañas del dashboard, acceso y capturas
- [docs/reference/](docs/reference/) — Material de referencia de la API OANDA v20
- [CHANGELOG.md](CHANGELOG.md) — Historial de versiones y notas para actualizar

---

## Contribuir

Las contribuciones son bienvenidas. Lee primero [CONTRIBUTING.es.md](CONTRIBUTING.es.md), el [código de conducta](CODE_OF_CONDUCT.es.md) y la [política de seguridad](SECURITY.es.md). Nunca compartas credenciales reales de OANDA en issues o pull requests.

---

## Licencia

GNU General Public License v3.0 — ver [LICENSE](LICENSE).

Operar en los mercados implica riesgo. Este software no garantiza resultados; pruébalo primero en una cuenta de práctica.

## Soporte

- **Issues:** [Reportar un error](https://github.com/hvilleg-dev/OANDA-MCP/issues)
- **Skill para agentes:** [agensi.io/skills/oanda-mcp](https://www.agensi.io/skills/oanda-mcp)
