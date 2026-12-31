# Seguridad

[English](SECURITY.md) · **Español**

Este servidor puede enviar órdenes reales a una cuenta de un bróker, así que los reportes de seguridad nos importan mucho.

## Cómo reportar un problema

Reporta los problemas de seguridad en privado con los [avisos de seguridad de GitHub](https://github.com/hvilleg-dev/OANDA-MCP/security/advisories/new), no en issues públicos. Cuéntanos qué ejecutaste, qué pasó y la versión (mira [CHANGELOG.md](CHANGELOG.md)).

**Nunca incluyas credenciales reales** en un reporte, un issue o un pull request: ni el token de la API de OANDA, ni el ID de cuenta, ni `OANDA_MCP_API_KEY`, ni la URL de la base de datos, ni registros que los contengan. Usa una cuenta de práctica y valores inventados. Si publicaste un secreto por error, revócalo de inmediato en tu cuenta de OANDA.

## Versiones con soporte

| Versión | Soporte |
|---|---|
| 5.x | Sí |
| 4.x y anteriores | No: actualiza (mira las notas en [CHANGELOG.md](CHANGELOG.md)) |

## Protecciones incluidas

La lista completa está en el README, en [Seguridad y controles de riesgo](README.es.md#seguridad-y-controles-de-riesgo). En resumen:

- Cada cliente necesita una clave de API, y el servidor solo escucha en tu máquina salvo que cambies `HOST`.
- Las cuentas reales quedan en solo lectura hasta que pongas `ALLOW_LIVE_TRADING=true`.
- Las órdenes nuevas pasan por un interruptor de parada, un tamaño máximo, una lista de instrumentos permitidos y un límite de órdenes por minuto.
- La CI revisa las dependencias con `pip-audit`, y Dependabot propone actualizaciones cada semana.

Operar en los mercados implica riesgo. Prueba cada cambio primero en una cuenta de práctica.
