FROM node:22-bookworm-slim AS frontend

WORKDIR /src

COPY frontend/ ./

RUN npm ci && npm run build

FROM nginx:1.27

COPY nginx/nginx.conf /etc/nginx/nginx.conf
COPY --from=frontend /src/dist/ /usr/share/nginx/html/
