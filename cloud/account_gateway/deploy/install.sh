#!/usr/bin/env bash
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "Please run this installer as root." >&2
  exit 1
fi

DOMAIN="${1:-47.93.129.147.sslip.io}"
if [[ ! "${DOMAIN}" =~ ^[A-Za-z0-9.-]+$ ]]; then
  echo "Invalid domain: ${DOMAIN}" >&2
  exit 1
fi

SOURCE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_DIR="/opt/harry-account-gateway"
CONFIG_DIR="/etc/harry-account-gateway"
DATA_DIR="/var/lib/harry-account-gateway"
SERVICE_NAME="harry-account-gateway"

if ! command -v caddy >/dev/null 2>&1 || ! python3 -c 'import cryptography' >/dev/null 2>&1; then
  apt-get update
  DEBIAN_FRONTEND=noninteractive apt-get install -y caddy python3-cryptography
fi

if ! id harry-gateway >/dev/null 2>&1; then
  useradd --system --home-dir "${DATA_DIR}" --shell /usr/sbin/nologin harry-gateway
fi

install -d -m 0755 -o root -g root "${APP_DIR}"
install -d -m 0750 -o root -g harry-gateway "${CONFIG_DIR}"
install -d -m 0750 -o harry-gateway -g harry-gateway "${DATA_DIR}"
install -d -m 0755 -o caddy -g caddy /var/log/caddy 2>/dev/null || install -d -m 0755 /var/log/caddy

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
HARRY_ACCOUNT_PUBLIC_ORIGIN=https://${DOMAIN}
HARRY_ACCOUNT_ENCRYPTION_KEY=${ENCRYPTION_KEY}
HARRY_ACCOUNT_ADMIN_TOKEN=${ADMIN_TOKEN}
EOF
elif ! grep -q '^HARRY_ACCOUNT_ADMIN_TOKEN=' "${SERVICE_ENV}"; then
  printf '\nHARRY_ACCOUNT_ADMIN_TOKEN=%s\n' "${ADMIN_TOKEN}" >>"${SERVICE_ENV}"
fi
sed -i "s|^HARRY_ACCOUNT_PUBLIC_ORIGIN=.*|HARRY_ACCOUNT_PUBLIC_ORIGIN=https://${DOMAIN}|" "${SERVICE_ENV}"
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

CADDYFILE="/etc/caddy/Caddyfile"
if [[ -f "${CADDYFILE}" ]] && ! grep -q 'managed-by-harry-account-gateway' "${CADDYFILE}"; then
  cp "${CADDYFILE}" "${CADDYFILE}.bak.$(date +%Y%m%d%H%M%S)"
fi
TMP_CADDY="$(mktemp)"
trap 'rm -f "${TMP_CADDY}"' EXIT
{
  echo "# managed-by-harry-account-gateway"
  sed "s/__DOMAIN__/${DOMAIN}/g" "${SOURCE_DIR}/deploy/Caddyfile.template"
} >"${TMP_CADDY}"
caddy validate --config "${TMP_CADDY}" --adapter caddyfile >/dev/null
install -m 0644 -o root -g root "${TMP_CADDY}" "${CADDYFILE}"

systemctl daemon-reload
systemctl enable "${SERVICE_NAME}.service" >/dev/null
systemctl restart "${SERVICE_NAME}.service"
systemctl enable caddy >/dev/null
systemctl reload caddy 2>/dev/null || systemctl restart caddy

for attempt in $(seq 1 30); do
  if curl -fsS --max-time 2 http://127.0.0.1:8787/health >/dev/null; then
    echo "Account gateway is healthy on 127.0.0.1:8787 for https://${DOMAIN}"
    exit 0
  fi
  sleep 1
done
echo "Account gateway did not become healthy; inspect journalctl -u ${SERVICE_NAME}" >&2
exit 1
