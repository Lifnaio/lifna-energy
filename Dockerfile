FROM node:22-alpine AS web-build
WORKDIR /build/frontend
# Install exactly what the lockfile pins, as CI does.
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --ignore-scripts
COPY frontend ./
RUN npm run build

FROM python:3.12-slim
LABEL org.opencontainers.image.title="lifnaEnergy"
LABEL org.opencontainers.image.description="A comfortable home. Smarter energy."
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY alembic.ini ./
COPY backend ./backend
COPY --from=web-build /build/backend/static ./backend/static
RUN useradd --create-home appuser && mkdir -p /app/data && chown -R appuser:appuser /app
USER appuser
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8000"]
