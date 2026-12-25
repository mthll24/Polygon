FROM python:3.12-slim

# PROXY задают только для сборки в корпоративной сети.
ARG PROXY=""
RUN if [ -n "$PROXY" ]; then \
        export http_proxy="$PROXY" https_proxy="$PROXY" no_proxy="localhost,127.0.0.1"; \
    fi \
    && apt-get update \
    && apt-get install -y --no-install-recommends skopeo xfsprogs openssl default-jre-headless \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY pyproject.toml constraints.txt ./
COPY app ./app
COPY alembic.ini ./
COPY migrations ./migrations

# Зеркало и исключение для его сертификата нужны только за корпоративным прокси.
RUN if [ -n "$PROXY" ]; then \
        export http_proxy="$PROXY" https_proxy="$PROXY" no_proxy="localhost,127.0.0.1" \
            PIP_INDEX_URL="https://pypi.tuna.tsinghua.edu.cn/simple" \
            PIP_TRUSTED_HOST="pypi.tuna.tsinghua.edu.cn"; \
    fi \
    && pip install --no-cache-dir -c constraints.txt .

# Команду api и worker задаёт docker compose.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
