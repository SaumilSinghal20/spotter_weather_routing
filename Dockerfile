FROM node:20-alpine AS frontend
WORKDIR /app/frontend
COPY frontend/package.json ./
RUN npm install
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
COPY backend/requirements.txt backend/
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend/ backend/
COPY --from=frontend /app/frontend/dist frontend/dist
WORKDIR /app/backend
ENV DJANGO_DEBUG=0
CMD ["sh", "-c", "python manage.py collectstatic --noinput && gunicorn config.wsgi --timeout 180 --workers 1 --threads 4 --bind 0.0.0.0:${PORT:-8000}"]
