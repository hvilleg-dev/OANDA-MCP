# Contributing to OANDA MCP Server

**English** · [Español](CONTRIBUTING.es.md)

Thanks for helping. Small, focused pull requests are easiest to review.

## Setup

```bash
git clone https://github.com/hvilleg-dev/OANDA-MCP.git
cd OANDA-MCP
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
pytest tests
```

You need Python 3.11 or newer. The tests always mock OANDA: you don't need an account or a token to run them.

## Rules that keep people's money safe

- **Practice accounts only** while you develop. Never test against a live account.
- **Never commit or paste real credentials**: OANDA tokens, account IDs, `OANDA_MCP_API_KEY`, database URLs. Use `.env` (ignored by git) and made-up values in tests.
- **Don't weaken the risk controls** (kill switch, read-only live accounts, order size, instrument allowlist, rate limits) without a test and a note in the pull request explaining why.
- Security problems go through the [security policy](SECURITY.md), not public issues.

## Making changes

1. Create a branch: `git checkout -b feat/new-tool-action`.
2. Add or update tests in `tests/`.
3. Run the same checks as CI:
   ```bash
   black --check oanda_mcp server.py tests scripts
   mypy
   pytest tests --cov
   ```
4. Update [CHANGELOG.md](CHANGELOG.md) and both READMEs (English and Spanish) when behavior changes.
5. Use [Conventional Commits](https://www.conventionalcommits.org/): `feat(orders): add trailing stop to modify`.
6. Open a pull request against `main`.

If your change affects how the server is installed, configured or used, say so in the pull request: the agent skill on [agensi.io](https://www.agensi.io/skills/oanda-mcp) is then updated to match.

Please follow the [code of conduct](CODE_OF_CONDUCT.md).
