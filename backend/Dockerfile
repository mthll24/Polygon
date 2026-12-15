FROM python:3.12-slim

# Прокси только на сборку (apt, pip). В рантайме его быть не должно:
# воркер ходит на registry:5000 и другие внутренние имена, которые
# корпоративный прокси не резолвит.
ARG PROXY
ENV HTTP_PROXY=$PROXY \
    HTTPS_PROXY=$PROXY \
    http_proxy=$PROXY \
    https_proxy=$PROXY \
    NO_PROXY="localhost,127.0.0.1"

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

# pypi.org прокси контура подменяет сертификатом, pip падает на проверке TLS.
# Зеркало из рабочего примера dgf-web: доступно через прокси с валидным сертификатом.
ENV PIP_INDEX_URL="https://pypi.tuna.tsinghua.edu.cn/simple" \
    PIP_TRUSTED_HOST="pypi.tuna.tsinghua.edu.cn"

RUN pip install --no-cache-dir -c constraints.txt .

ENV HTTP_PROXY= \
    HTTPS_PROXY= \
    http_proxy= \
    https_proxy= \
    NO_PROXY="localhost,127.0.0.1" \
    PIP_INDEX_URL= \
    PIP_TRUSTED_HOST=

# Команду api и worker задаёт docker compose.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
