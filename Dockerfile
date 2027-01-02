FROM python:3.11-slim

# Lets the official MCP Registry verify that this image belongs to io.github.hvilleg-dev/oanda-mcp
LABEL io.modelcontextprotocol.server.name="io.github.hvilleg-dev/oanda-mcp" \
      org.opencontainers.image.source="https://github.com/hvilleg-dev/OANDA-MCP"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=8000

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Only the application code goes into the image (see .dockerignore)
COPY oanda_mcp ./oanda_mcp
COPY server.py .

# Run as an unprivileged user
RUN useradd --create-home --uid 10001 appuser && mkdir -p /app/logs && chown -R appuser /app
USER appuser

EXPOSE 8000

# Inside the container the server listens on 0.0.0.0, so OANDA_MCP_API_KEY is required.
CMD ["python", "-m", "oanda_mcp"]
