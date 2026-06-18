### Frontend build ###
FROM node:20-alpine AS frontend
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund --legacy-peer-deps
COPY frontend/ ./
RUN npm run build


### Python runtime ###
FROM python:3.12-slim AS runtime

WORKDIR /app

COPY pyproject.toml ./
COPY synthamp ./synthamp
RUN pip install --no-cache-dir . \
    && find /usr/local/lib/python3.12 -name '__pycache__' -type d -exec rm -rf {} + \
    && find /usr/local/lib/python3.12 -name '*.pyc' -delete \
    && rm -rf /root/.cache

COPY --from=frontend /build/frontend/dist /app/frontend

ENV SYNTHAMP_FRONTEND_DIR=/app/frontend \
    SYNTHAMP_DATA_DIR=/data \
    SYNTHAMP_HOST=0.0.0.0 \
    SYNTHAMP_PORT=8000

EXPOSE 8000
VOLUME ["/data"]

CMD ["python", "-m", "synthamp.main"]
