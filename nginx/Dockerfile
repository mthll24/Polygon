FROM node:22-bookworm-slim AS frontend

WORKDIR /src

COPY frontend/ ./

# Исключение для сертификата корпоративного прокси действует только на npm ci.
ARG PROXY=""
RUN if [ -n "$PROXY" ]; then \
        http_proxy="$PROXY" https_proxy="$PROXY" no_proxy="localhost,127.0.0.1" \
            npm_config_strict_ssl=false npm ci; \
    else \
        npm ci; \
    fi && npm run build

FROM nginx:1.27

RUN mkdir -p /var/lib/polygon-metrics && chown nginx:nginx /var/lib/polygon-metrics
COPY nginx/telemetry.js nginx/telemetry.conf /etc/nginx/
COPY nginx/nginx.conf /etc/nginx/nginx.conf
COPY nginx/stopped.html /usr/share/nginx/dump/stopped.html
COPY nginx/apps/00-placeholder.conf /usr/share/dump/nginx-seed/00-placeholder.conf
COPY nginx/apps/cabinet-body.directive /usr/share/dump/nginx-seed/cabinet-body.directive
COPY nginx/40-dump-routes.sh /docker-entrypoint.d/40-dump-routes.sh
RUN chmod 755 /docker-entrypoint.d/40-dump-routes.sh
COPY --from=frontend /src/dist/ /usr/share/nginx/html/
COPY tools/polygon-db.mjs /usr/share/nginx/html/polygon-db.mjs
