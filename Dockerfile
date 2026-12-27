FROM node:22-alpine AS frontend

WORKDIR /frontend

COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund

COPY frontend/tsconfig.json ./
COPY frontend/src ./src
COPY frontend/index.html frontend/styles.css ./
RUN npm run build


FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY backend ./backend
COPY migrations ./migrations
COPY config ./config
COPY scripts ./scripts
COPY frontend/index.html frontend/styles.css frontend/sw.js frontend/icon.svg frontend/manifest.webmanifest ./frontend/
COPY --from=frontend /frontend/dist ./frontend/dist

EXPOSE 8000

CMD ["sh", "-c", "python scripts/migrate.py && uvicorn backend.app.main:app --host 0.0.0.0 --port 8000"]
