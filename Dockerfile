FROM python:3.13.14-slim-bookworm@sha256:67a1e1f215ccda113cfc024e8639049257e88f273898f595b61476d128d387e8

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000 \
    CHECK_DB=/tmp/service-checks.sqlite3

WORKDIR /app
COPY requirements-container.lock ./
RUN python -m pip install --no-cache-dir --disable-pip-version-check -r requirements-container.lock \
    && useradd --create-home --uid 10001 app

COPY python/server.py python/first_tool.py ./
COPY --chmod=755 container-entrypoint.sh /usr/local/bin/mcp-server

USER app
EXPOSE 8000
CMD ["/usr/local/bin/mcp-server"]
