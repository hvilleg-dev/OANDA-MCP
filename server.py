"""Convenience launcher: ``python server.py`` starts the OANDA MCP server.

The application code lives in the ``oanda_mcp`` package. This file is kept so
existing setups that run ``python server.py`` keep working; it is the same as
``python -m oanda_mcp``.
"""

from oanda_mcp.server import main

if __name__ == "__main__":
    main()
