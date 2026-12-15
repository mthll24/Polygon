FROM node:22-bookworm-slim AS frontend

# Прокси только на сборку (npm ci). В финальную стадию не попадает.
# strict-ssl=false: прокси контура терминирует TLS своим сертификатом,
# аналогично PIP_TRUSTED_HOST в backend/Dockerfile.
ARG PROXY
ENV HTTP_PROXY=$PROXY \
    HTTPS_PROXY=$PROXY \
    http_proxy=$PROXY \
    https_proxy=$PROXY \
    NO_PROXY="localhost,127.0.0.1" \
    npm_config_strict_ssl=false

WORKDIR /src

COPY frontend/ ./

RUN npm ci && npm run build

FROM nginx:1.27

COPY nginx/nginx.conf /etc/nginx/nginx.conf
COPY nginx/stopped.html /usr/share/nginx/dump/stopped.html
COPY nginx/apps/00-placeholder.conf /usr/share/dump/nginx-seed/00-placeholder.conf
COPY nginx/apps/cabinet-body.directive /usr/share/dump/nginx-seed/cabinet-body.directive
COPY nginx/40-dump-routes.sh /docker-entrypoint.d/40-dump-routes.sh
RUN chmod 755 /docker-entrypoint.d/40-dump-routes.sh
COPY --from=frontend /src/dist/ /usr/share/nginx/html/
COPY tools/polygon-db.mjs /usr/share/nginx/html/polygon-db.mjs
