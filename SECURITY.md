# Security

**English** · [Español](SECURITY.es.md)

This server can place real orders on a brokerage account, so security reports matter a lot to us.

## Reporting a problem

Please report security problems privately through [GitHub security advisories](https://github.com/hvilleg-dev/OANDA-MCP/security/advisories/new), not in public issues. Tell us what you ran, what happened and the version (see [CHANGELOG.md](CHANGELOG.md)).

**Never include real credentials** in a report, an issue or a pull request: no OANDA API token, account ID, `OANDA_MCP_API_KEY`, database URL or logs that contain them. Use a practice account and made-up values. If you posted a secret by mistake, revoke it in your OANDA account at once.

## Supported versions

| Version | Supported |
|---|---|
| 5.x | Yes |
| 4.x and older | No: please upgrade (see the upgrade notes in [CHANGELOG.md](CHANGELOG.md)) |

## Built-in protections

The full list is in the README under [Security and risk controls](README.md#security-and-risk-controls). In short:

- Every client needs an API key, and the server listens only on your machine unless you change `HOST`.
- Live accounts are read-only until you set `ALLOW_LIVE_TRADING=true`.
- New orders go through a kill switch, a maximum order size, an instrument allowlist and an order rate limit.
- Dependencies are audited with `pip-audit` in CI, and Dependabot proposes updates weekly.

Trading involves risk. Test every change on a practice account first.
