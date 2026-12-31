# Contribuir a OANDA MCP Server

[English](CONTRIBUTING.md) · **Español**

Gracias por ayudar. Los pull requests pequeños y enfocados son los más fáciles de revisar.

## Preparación

```bash
git clone https://github.com/hvilleg-dev/OANDA-MCP.git
cd OANDA-MCP
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
pytest tests
```

Necesitas Python 3.11 o superior. Las pruebas siempre simulan OANDA: no necesitas cuenta ni token para correrlas.

## Reglas que cuidan el dinero de las personas

- **Solo cuentas de práctica** mientras desarrollas. Nunca pruebes con una cuenta real.
- **Nunca subas ni pegues credenciales reales**: tokens de OANDA, IDs de cuenta, `OANDA_MCP_API_KEY`, URLs de base de datos. Usa `.env` (git lo ignora) y valores inventados en las pruebas.
- **No debilites los controles de riesgo** (interruptor de parada, cuentas reales en solo lectura, tamaño de orden, lista de instrumentos, límites) sin una prueba y una nota en el pull request que explique por qué.
- Los problemas de seguridad van por la [política de seguridad](SECURITY.es.md), no por issues públicos.

## Cómo hacer cambios

1. Crea una rama: `git checkout -b feat/nueva-accion`.
2. Agrega o actualiza pruebas en `tests/`.
3. Ejecuta las mismas revisiones que la CI:
   ```bash
   black --check oanda_mcp server.py tests scripts
   mypy
   pytest tests --cov
   ```
4. Actualiza [CHANGELOG.md](CHANGELOG.md) y los dos README (inglés y español) cuando cambie el comportamiento.
5. Usa [Conventional Commits](https://www.conventionalcommits.org/es/): `feat(orders): agregar trailing stop al modificar`.
6. Abre el pull request contra `main`.

Si tu cambio afecta cómo se instala, configura o usa el servidor, dilo en el pull request: así se actualiza también la skill para agentes en [agensi.io](https://www.agensi.io/skills/oanda-mcp).

Por favor, sigue el [código de conducta](CODE_OF_CONDUCT.es.md).
