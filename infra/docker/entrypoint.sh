#!/bin/sh
# EtchBI container entrypoint, installed in the image as /usr/local/bin/etchbi.
#
# Usage: etchbi [api | worker | <backend.cli command> ...]
#   The role is the first argument, else $ETCHBI_ROLE, else "api".
#
# Runs for every role, before anything else:
#   Secrets. KMS_MASTER_KEY and ETCHBI_SESSION_SECRET come from the environment
#   when set and non-empty. Otherwise they are read from ETCHBI_SECRETS_FILE
#   (default /var/lib/etchbi/secrets.env). Missing keys are generated on first
#   start and stored there, mode 600. Values are never printed.
#
# Role api only (before the server starts):
#   1. Migrations, when ETCHBI_MIGRATE_ON_START is 1. A failure stops the start.
#   2. model-check setup, when ETCHBI_MODEL_CHECK_SETUP_ON_START is 1. A failure
#      prints one warning and the start continues.
set -eu

cd /app

SECRETS_FILE="${ETCHBI_SECRETS_FILE:-/var/lib/etchbi/secrets.env}"
SECRET_KEYS="KMS_MASTER_KEY ETCHBI_SESSION_SECRET"

log() {
  printf 'etchbi: %s\n' "$*" >&2
}

# generate KEY: print a new random value for KEY.
generate() {
  case "$1" in
    KMS_MASTER_KEY) python -c 'import secrets; print(secrets.token_hex(32))' ;;
    ETCHBI_SESSION_SECRET) python -c 'import secrets; print(secrets.token_urlsafe(48))' ;;
    *) log "no generator for $1"; return 1 ;;
  esac
}

# stored KEY: print the value of KEY in the secrets file (empty if absent).
stored() {
  [ -f "$SECRETS_FILE" ] || return 0
  awk -v prefix="$1=" 'index($0, prefix) == 1 { print substr($0, length(prefix) + 1); exit }' "$SECRETS_FILE"
}

ensure_secrets() {
  missing=""
  for key in $SECRET_KEYS; do
    eval "from_env=\${$key:-}"
    if [ -z "$from_env" ]; then
      missing="$missing $key"
    fi
  done
  if [ -z "$missing" ]; then
    return 0
  fi

  dir=$(dirname -- "$SECRETS_FILE")
  umask 077
  # The image runs as a non-root user. A volume made by an older, root-running
  # image is root-owned; fail with one clear message instead of a raw error.
  if ! mkdir -p -- "$dir" 2>/dev/null || [ ! -w "$dir" ] \
      || { [ -e "$SECRETS_FILE" ] && { [ ! -r "$SECRETS_FILE" ] || [ ! -w "$SECRETS_FILE" ]; }; }; then
    log "error: cannot read and write $SECRETS_FILE as uid $(id -u):$(id -g). The volume is likely owned by root from an older image. Fix ownership with 'chown -R $(id -u):$(id -g)' on the volume, or remove the volume."
    exit 1
  fi

  if [ ! -e "$SECRETS_FILE" ]; then
    # Build the file in a temp file beside it, then link it into place. ln
    # fails if the target already exists, so a concurrent first start cannot
    # replace the file another container just wrote.
    tmp=$(mktemp "$dir/.secrets.XXXXXX")
    trap 'rm -f -- "$tmp"' EXIT
    for key in $missing; do
      value=$(generate "$key")
      printf '%s=%s\n' "$key" "$value" >> "$tmp"
    done
    chmod 600 "$tmp"
    if ln "$tmp" "$SECRETS_FILE" 2>/dev/null; then
      log "generated secrets in $SECRETS_FILE"
    fi
    rm -f -- "$tmp"
    trap - EXIT
  fi

  for key in $missing; do
    value=$(stored "$key")
    if [ -z "$value" ]; then
      if grep -q "^$key=" "$SECRETS_FILE"; then
        # Never generate over a present line: that would silently change the key.
        log "error: $key is empty in $SECRETS_FILE; set it there or remove the line"
        exit 1
      fi
      # The file exists but lacks this key: append it, never rewrite the file.
      value=$(generate "$key")
      printf '%s=%s\n' "$key" "$value" >> "$SECRETS_FILE"
      log "added $key to $SECRETS_FILE"
    fi
    export "$key=$value"
  done
}

ensure_secrets

role="${1:-${ETCHBI_ROLE:-api}}"
if [ "$#" -gt 0 ]; then shift; fi

if [ "$role" = api ]; then
  if [ "${ETCHBI_MIGRATE_ON_START:-1}" = 1 ]; then
    log "running database migrations"
    if ! python -m alembic -c backend/alembic.ini upgrade head; then
      log "error: database migrations failed; the api did not start"
      exit 1
    fi
  fi
  if [ "${ETCHBI_MODEL_CHECK_SETUP_ON_START:-1}" = 1 ]; then
    if ! python -m backend.cli model-check setup > /dev/null; then
      log "warning: model-check setup failed; continuing without refreshing the built-in model-check data"
    fi
  fi
  exec python -m backend.cli api --host 0.0.0.0 --port "${PORT:-8000}" "$@"
fi

case "$role" in
  worker) exec python -m backend.cli worker "$@" ;;
  *) exec python -m backend.cli "$role" "$@" ;;
esac
