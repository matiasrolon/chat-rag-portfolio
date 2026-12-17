# syntax=docker/dockerfile:1
# Etapa 1: compilación e instalación de dependencias en un entorno virtual aislado
# (reduce el tamaño final de la imagen para aprovechar el límite gratuito de Artifact Registry)
FROM python:3.11-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /build

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

# Etapa 2: imagen final liviana para Google Cloud Run
FROM python:3.11-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    PORT=8080 \
    CHROMA_PERSIST_DIR=/tmp/chroma_db

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
COPY app ./app
COPY alembic.ini ./alembic.ini
COPY alembic ./alembic

# Crear un usuario sin privilegios de root y asegurar permisos de escritura para Chroma
RUN useradd --create-home --shell /bin/bash appuser \
    && mkdir -p /tmp/chroma_db /app/local_storage \
    && chown -R appuser:appuser /app /tmp/chroma_db

USER appuser

EXPOSE 8080

# Se utiliza un solo worker para evitar bloqueos concurrentes en SQLite/Chroma dentro del contenedor.
# --proxy-headers y --forwarded-allow-ips='*' permiten obtener la IP real detrás de Cloud Run.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080} --workers 1 --proxy-headers --forwarded-allow-ips='*'"]
