#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." >/dev/null 2>&1 && pwd)"
cd "$ROOT_DIR"

CHECK_ONLY=0
EDITION_REQUEST=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --check|--dry-run)
      CHECK_ONLY=1
      shift
      ;;
    --edition)
      [[ $# -ge 2 ]] || {
        echo "ERROR: --edition requires account or local_key." >&2
        exit 2
      }
      EDITION_REQUEST="$2"
      shift 2
      ;;
    --edition=*)
      EDITION_REQUEST="${1#*=}"
      shift
      ;;
    *)
      echo "ERROR: unknown argument: $1" >&2
      exit 2
      ;;
  esac
done

EDITION=""
if [[ -n "$EDITION_REQUEST" ]]; then
  case "$EDITION_REQUEST" in
    account) EDITION="account" ;;
    local_key|local-key) EDITION="local_key" ;;
    *)
      echo "ERROR: invalid --edition value: $EDITION_REQUEST (expected account or local_key)." >&2
      exit 2
      ;;
  esac
fi
ENVIRONMENT_EDITION="${HARRY_BUILD_EDITION:-}"
if [[ -n "$ENVIRONMENT_EDITION" ]]; then
  case "$ENVIRONMENT_EDITION" in
    account|local_key) ;;
    *)
      echo "ERROR: HARRY_BUILD_EDITION must be account or local_key." >&2
      exit 2
      ;;
  esac
  if [[ -n "$EDITION" && "$EDITION" != "$ENVIRONMENT_EDITION" ]]; then
    echo "ERROR: HARRY_BUILD_EDITION=$ENVIRONMENT_EDITION conflicts with --edition $EDITION." >&2
    exit 2
  fi
  EDITION="$ENVIRONMENT_EDITION"
fi
EDITION="${EDITION:-account}"
export HARRY_BUILD_EDITION="$EDITION"
export VITE_HARRY_EDITION="$EDITION"
echo "BUILD-EDITION edition=$EDITION"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "ERROR: macOS release preparation is Darwin-only." >&2
  exit 1
fi
if [[ "$(uname -m)" != "arm64" ]]; then
  echo "ERROR: Apple Silicon arm64 is required." >&2
  exit 1
fi

SIGNING_IDENTITY="${APPLE_SIGNING_IDENTITY:-}"
NOTARY_PROFILE="${APPLE_NOTARY_KEYCHAIN_PROFILE:-}"
NOTARY_API_PRESENT=0
if [[ -n "${APPLE_API_KEY_PATH:-}" || -n "${APPLE_API_KEY:-}" || -n "${APPLE_API_ISSUER:-}" || -n "${APPLE_API_KEY_ID:-}" ]]; then
  NOTARY_API_PRESENT=1
fi
if [[ -n "$SIGNING_IDENTITY" ]]; then
  if [[ -n "$NOTARY_PROFILE" || "$NOTARY_API_PRESENT" == "1" ]]; then
    echo "RELEASE-SIGNING mode=developer_id_configured notarization=requested"
  else
    echo "RELEASE-SIGNING mode=developer_id_configured notarization=disabled"
  fi
else
  echo "RELEASE-SIGNING mode=adhoc_local notarization=disabled"
  if [[ -n "$NOTARY_PROFILE" || "$NOTARY_API_PRESENT" == "1" ]]; then
    echo "WARN: notarization variables are present without APPLE_SIGNING_IDENTITY; they will be ignored." >&2
  fi
fi

for required in \
  src-tauri/Info.plist \
  src-tauri/Entitlements.plist \
  src-tauri/tauri.macos.conf.json \
  frontend/package.json \
  scripts/build_sidecar.py; do
  [[ -f "$required" ]] || {
    echo "ERROR: missing release input: $required" >&2
    exit 1
  }
done

python_bin="${HARRY_PYTHON:-}"
if [[ -z "$python_bin" ]]; then
  for candidate in \
    "$ROOT_DIR/.venv/bin/python" \
    "$ROOT_DIR/.venv-v2/bin/python" \
    "python3"; do
    if [[ "$candidate" == "python3" ]] || [[ -x "$candidate" ]]; then
      if "$candidate" -c "import PyInstaller" >/dev/null 2>&1; then
        python_bin="$candidate"
        break
      fi
    fi
  done
fi
if [[ -z "$python_bin" ]]; then
  echo "ERROR: install the public PyInstaller build dependency." >&2
  exit 1
fi
"$python_bin" scripts/build_sidecar.py --check --edition "$EDITION"
plutil -lint src-tauri/Info.plist src-tauri/Entitlements.plist

if [[ "$CHECK_ONLY" == "1" ]]; then
  ./scripts/package-app.sh --check --edition "$EDITION"
  echo "MACOS-RELEASE-CHECK PASS"
  exit 0
fi

echo ">> Preparing $EDITION release artifacts with optional Developer ID signing and notarization."
./scripts/package-app.sh --edition "$EDITION"
echo "MACOS-RELEASE PREPARED"
