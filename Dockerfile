FROM python:3.11-slim AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build

COPY requirements.txt pyproject.toml README.md ./
COPY mapanchor/ mapanchor/
COPY api/ api/
COPY LICENSE NOTICE ./

RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir -r requirements.txt \
    && /opt/venv/bin/pip install --no-cache-dir --no-deps .

FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH \
    MAPANCHOR_DATA_DIR=/data \
    MAPANCHOR_BUILTIN_GAZETTEER_DIR=/app/builtin \
    MAPANCHOR_GAZETTEER_AUTO_INSTALL=false

ARG MAPANCHOR_COVERAGE=europe-med
ARG MAPANCHOR_GEONAMES_URL=https://download.geonames.org/export/dump/

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --home-dir /app --shell /usr/sbin/nologin app \
    && mkdir -p /app/builtin /data \
    && chown app:app /app/builtin /data

COPY --from=builder --chown=app:app /opt/venv /opt/venv

VOLUME ["/data"]

EXPOSE 8000

USER app

RUN MAPANCHOR_DATA_DIR=/app/builtin MAPANCHOR_GEONAMES_URL="$MAPANCHOR_GEONAMES_URL" \
    mapanchor gazetteer install --coverage "$MAPANCHOR_COVERAGE" \
    && chmod -R a-w /app/builtin

CMD ["uvicorn", "api.app:app", "--host", "0.0.0.0", "--port", "8000"]
