#!/bin/sh
# Do not run envsubst over nginx.conf: $host must stay.
set -eu

if [ -z "${NGINX_APPS_DIR:-}" ]; then
  echo "NGINX_APPS_DIR is empty" >&2
  exit 1
fi

case "$NGINX_APPS_DIR" in
  /*) ;;
  *)
    echo "NGINX_APPS_DIR is invalid" >&2
    exit 1
    ;;
esac

case "$NGINX_APPS_DIR" in
  *[!A-Za-z0-9/_.-]*)
    echo "NGINX_APPS_DIR is invalid" >&2
    exit 1
    ;;
esac

# A browser preconnect can keep a retiring worker's stopped route alive.
# Limit only the wait for request headers on local installations.
header_timeout=""
case "${CABINET_DOMAIN:-}" in
  localhost|127.0.0.1|::1) header_timeout="client_header_timeout 2s;" ;;
esac

tmp="$(mktemp)"
sed -e "s#__NGINX_APPS_DIR__#${NGINX_APPS_DIR}#g" \
    -e "s|# __LOCAL_HEADER_TIMEOUT__|$header_timeout|" /etc/nginx/nginx.conf > "$tmp"
cat "$tmp" > /etc/nginx/nginx.conf
rm -f "$tmp"

mkdir -p "$NGINX_APPS_DIR"
seed=/usr/share/dump/nginx-seed
if [ ! -f "$NGINX_APPS_DIR/00-placeholder.conf" ]; then
  cp "$seed/00-placeholder.conf" "$NGINX_APPS_DIR/00-placeholder.conf"
fi
if [ ! -f "$NGINX_APPS_DIR/cabinet-body.directive" ]; then
  cp "$seed/cabinet-body.directive" "$NGINX_APPS_DIR/cabinet-body.directive"
fi
