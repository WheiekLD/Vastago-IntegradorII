# ---- Etapa 1: compilar el frontend React ----
FROM node:22-alpine AS frontend
WORKDIR /app/frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN mkdir -p /app/backend && npm run build

# ---- Etapa 2: backend Flask + frontend compilado ----
FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 APP_ENV=production
WORKDIR /app
# El cliente 16 coincide con postgresMajorVersion de render.yaml, también al restaurar.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl \
    && install -d /usr/share/postgresql-common/pgdg \
    && curl --fail --silent --show-error https://www.postgresql.org/media/keys/ACCC4CF8.asc -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
    && . /etc/os-release \
    && printf 'Types: deb\nURIs: https://apt.postgresql.org/pub/repos/apt\nSuites: %s-pgdg\nComponents: main\nSigned-By: /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc\n' "$VERSION_CODENAME" > /etc/apt/sources.list.d/pgdg.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client-16 \
    && rm -rf /var/lib/apt/lists/*
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend/ backend/
COPY db/ db/
COPY ml-service/forecast_output.json ml-service/forecast_output.json
COPY --from=frontend /app/backend/static backend/static
RUN useradd -m -u 10001 appuser && chown -R appuser /app
USER appuser
WORKDIR /app/backend
EXPOSE 8000
# Primer arranque: crea esquema y datos solo si la BD está vacía; luego inicia gunicorn
CMD ["sh", "-c", "python -m app.seed --if-empty && python -m app.migrate && python -m app.demo_data && python -m app.revision && exec gunicorn -c gunicorn.conf.py wsgi:app"]
