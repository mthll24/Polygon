FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends skopeo xfsprogs \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY pyproject.toml constraints.txt ./
COPY app ./app
COPY alembic.ini ./
COPY migrations ./migrations

RUN pip install --no-cache-dir -c constraints.txt .

# Команду api и worker задаёт docker compose.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
