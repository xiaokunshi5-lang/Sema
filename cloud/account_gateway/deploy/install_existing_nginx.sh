#!/usr/bin/env bash
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "Please run this installer as root." >&2
  exit 1
fi

DOMAIN="${1:-studio.closure.asia}"
PATH_PREFIX="${2:-harry-account}"
if [[ ! "${DOMAIN}" =~ ^[A-Za-z0-9.-]+$ || ! "${PATH_PREFIX}" =~ ^[A-Za-z0-9_-]+$ ]]; then
  echo "Invalid domain or path prefix." >&2
  exit 1
fi

SOURCE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_DIR="/opt/harry-account-gateway"
CONFIG_DIR="/etc/harry-account-gateway"
DATA_DIR="/var/lib/harry-account-gateway"
SERVICE_NAME="harry-account-gateway"
STUDIO_CONFIG="/etc/nginx/conf.d/studio.conf"
LOCATION_SNIPPET="/etc/nginx/snippets/${PATH_PREFIX}-location.conf"

if ! python3 -c 'import cryptography' >/dev/null 2>&1; then
  apt-get update
  DEBIAN_FRONTEND=noninteractive apt-get install -y python3-cryptography
fi
if ! id harry-gateway >/dev/null 2>&1; then
  useradd --system --home-dir "${DATA_DIR}" --shell /usr/sbin/nologin harry-gateway
fi

install -d -m 0755 -o root -g root "${APP_DIR}"
install -d -m 0750 -o root -g harry-gateway "${CONFIG_DIR}"
install -d -m 0750 -o harry-gateway -g harry-gateway "${DATA_DIR}"
install -d -m 0755 -o root -g root /etc/nginx/snippets

install -m 0644 -o root -g root "${SOURCE_DIR}/server.py" "${APP_DIR}/server.py"
install -m 0644 -o root -g root "${SOURCE_DIR}/store.py" "${APP_DIR}/store.py"
install -m 0644 -o root -g root "${SOURCE_DIR}/admin_cli.py" "${APP_DIR}/admin_cli.py"
install -m 0644 -o root -g root "${SOURCE_DIR}/admin.html" "${APP_DIR}/admin.html"

SERVICE_ENV="${CONFIG_DIR}/service.env"
ADMIN_ENV="${CONFIG_DIR}/admin.env"
if [[ ! -f "${ADMIN_ENV}" ]]; then
  ADMIN_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
  umask 077
  cat >"${ADMIN_ENV}" <<EOF
HARRY_ACCOUNT_ADMIN_URL=http://127.0.0.1:8787
HARRY_ACCOUNT_ADMIN_TOKEN=${ADMIN_TOKEN}
EOF
fi
ADMIN_TOKEN="$(sed -n 's/^HARRY_ACCOUNT_ADMIN_TOKEN=//p' "${ADMIN_ENV}" | head -n 1)"
if [[ -z "${ADMIN_TOKEN}" ]]; then
  echo "Missing admin token in ${ADMIN_ENV}" >&2
  exit 1
fi
if [[ ! -f "${SERVICE_ENV}" ]]; then
  ENCRYPTION_KEY="$(python3 -c 'import base64,secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("="))')"
  umask 027
  cat >"${SERVICE_ENV}" <<EOF
HARRY_ACCOUNT_DB=${DATA_DIR}/accounts.db
HARRY_ACCOUNT_HOST=127.0.0.1
HARRY_ACCOUNT_PORT=8787
HARRY_ACCOUNT_SESSION_TTL_SECONDS=43200
HARRY_ACCOUNT_LOG_LEVEL=INFO
HARRY_ACCOUNT_PUBLIC_ORIGIN=https://${DOMAIN}/${PATH_PREFIX}
HARRY_ACCOUNT_ENCRYPTION_KEY=${ENCRYPTION_KEY}
HARRY_ACCOUNT_ADMIN_TOKEN=${ADMIN_TOKEN}
EOF
elif ! grep -q '^HARRY_ACCOUNT_ADMIN_TOKEN=' "${SERVICE_ENV}"; then
  printf '\nHARRY_ACCOUNT_ADMIN_TOKEN=%s\n' "${ADMIN_TOKEN}" >>"${SERVICE_ENV}"
fi
sed -i "s|^HARRY_ACCOUNT_PUBLIC_ORIGIN=.*|HARRY_ACCOUNT_PUBLIC_ORIGIN=https://${DOMAIN}/${PATH_PREFIX}|" "${SERVICE_ENV}"
chown root:root "${ADMIN_ENV}"
chmod 0600 "${ADMIN_ENV}"
chown root:harry-gateway "${SERVICE_ENV}"
chmod 0640 "${SERVICE_ENV}"
chown -R harry-gateway:harry-gateway "${DATA_DIR}"

install -m 0644 -o root -g root \
  "${SOURCE_DIR}/deploy/harry-account-gateway.service" \
  "/etc/systemd/system/${SERVICE_NAME}.service"
cat >/usr/local/bin/harry-account-admin <<'EOF'
#!/bin/sh
set -eu
exec /usr/bin/python3 /opt/harry-account-gateway/admin_cli.py \
  --env-file /etc/harry-account-gateway/admin.env "$@"
EOF
chmod 0700 /usr/local/bin/harry-account-admin

umask 022
cat >"${LOCATION_SNIPPET}" <<EOF
# managed-by-harry-account-gateway
location = /${PATH_PREFIX} {
    return 308 /${PATH_PREFIX}/;
}
location ^~ /${PATH_PREFIX}/v1/admin/ {
    return 404;
}
location ^~ /${PATH_PREFIX}/ {
    client_max_body_size 64k;
    proxy_pass http://127.0.0.1:8787/;
    proxy_http_version 1.1;
    proxy_set_header Host \$host;
    proxy_set_header X-Real-IP \$remote_addr;
    proxy_set_header X-Forwarded-For \$remote_addr;
    proxy_set_header X-Forwarded-Proto https;
    proxy_set_header Connection "";
    proxy_connect_timeout 3s;
    proxy_read_timeout 15s;
    proxy_send_timeout 15s;
    proxy_buffering on;
    access_log /var/log/nginx/harry-account-access.log;
    error_log /var/log/nginx/harry-account-error.log;
}
EOF
chmod 0644 "${LOCATION_SNIPPET}"

if [[ ! -f "${STUDIO_CONFIG}" ]]; then
  echo "Existing nginx config not found: ${STUDIO_CONFIG}" >&2
  exit 1
fi
STUDIO_BACKUP="/root/studio.conf.harry-backup.$(date +%Y%m%d%H%M%S)"
cp "${STUDIO_CONFIG}" "${STUDIO_BACKUP}"
chmod 0600 "${STUDIO_BACKUP}"
python3 - "${STUDIO_CONFIG}" "${PATH_PREFIX}" <<'PY'
from pathlib import Path
import sys

config_path = Path(sys.argv[1])
prefix = sys.argv[2]
text = config_path.read_text(encoding="utf-8")
include_line = f"    include /etc/nginx/snippets/{prefix}-location.conf;"
if include_line not in text:
    marker = "    location / { proxy_pass http://studio_backend; }"
    if marker not in text:
        raise SystemExit("Could not find the studio HTTPS location marker; refusing to edit nginx config.")
    text = text.replace(marker, f"{include_line}\n{marker}", 1)
    config_path.write_text(text, encoding="utf-8")
PY
if ! nginx -t; then
  cp "${STUDIO_BACKUP}" "${STUDIO_CONFIG}"
  echo "nginx config validation failed; original config restored." >&2
  exit 1
fi

systemctl daemon-reload
systemctl enable "${SERVICE_NAME}.service" >/dev/null
systemctl restart "${SERVICE_NAME}.service"
systemctl reload nginx

for attempt in $(seq 1 30); do
  if curl -fsS --max-time 2 http://127.0.0.1:8787/health >/dev/null; then
    echo "Account gateway is healthy at https://${DOMAIN}/${PATH_PREFIX}/"
    exit 0
  fi
  sleep 1
done
echo "Account gateway did not become healthy; inspect journalctl -u ${SERVICE_NAME}" >&2
exit 1
