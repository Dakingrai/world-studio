# World Studio FastAPI + NumPy + SQLite backend container for Cloudflare Containers (linux/amd64)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    WORLD_STUDIO_DB_PATH=/data/world_studio.sqlite \
    PORT=8080

WORKDIR /app

# Install runtime dependencies
COPY pyproject.toml VISION.md ./
COPY src/ ./src/
COPY deploy/cloudflare/server.py ./server.py

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir . \
    && mkdir -p /data

EXPOSE 8080

CMD ["python", "/app/server.py"]
