#!/bin/sh
# Replace only __NGINX_APPS_DIR__. Do not run envsubst over nginx.conf: $host must stay.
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

tmp="$(mktemp)"
sed "s#__NGINX_APPS_DIR__#${NGINX_APPS_DIR}#g" /etc/nginx/nginx.conf > "$tmp"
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
