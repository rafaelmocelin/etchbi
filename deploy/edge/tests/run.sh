#!/usr/bin/env bash
# Reproducible checks for the optional TLS edge (deploy/edge).
#
#   deploy/edge/tests/run.sh
#
# Uses only its own resources: a temporary directory with a generated CA and
# certificate, a uniquely named Compose project on random loopback ports, the
# synthetic stub API and pinned nginx and Python images. It reads no .env,
# touches no installed EtchBI, sends no real data and contacts nothing outside
# this machine once the images are present. Everything is removed on exit.
#
# Environment: DOCKER (docker binary, default "docker"), PYTHON (default
# "python3", 3.9 or later).
set -euo pipefail

DOCKER="${DOCKER:-docker}"
PYTHON="${PYTHON:-python3}"
TESTS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY="$(cd "$TESTS/../.." && pwd)"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/etchbi-edge-test.XXXXXX")"
PROJECT="etchbi-edge-test-$("${PYTHON:-python3}" -I -c "import secrets; print(secrets.token_hex(4))")"
: >"$WORK/empty.env"

# Run checks on non-default values so a test cannot pass on defaults alone.
export ETCHBI_EDGE_TEST_PYTHON_IMAGE="python:3.13-alpine@sha256:8451adc2cf05f2fb0c76ef80e3a9f9b6866b1d20137f6d39e9dc955c41cb7f56"
export ETCHBI_EDGE_CLIENT_RATE=30r/m ETCHBI_EDGE_CLIENT_BURST=3
export ETCHBI_EDGE_TOTAL_RATE=6r/m ETCHBI_EDGE_TOTAL_BURST=5
export ETCHBI_EDGE_RETRY_AFTER=3 ETCHBI_EDGE_HSTS_SECONDS=300
export ETCHBI_EDGE_BIND_HOST=127.0.0.1 ETCHBI_EDGE_SERVER_NAME=localhost

compose() {
  "$DOCKER" compose --project-name "$PROJECT" --project-directory "$DEPLOY" \
    --env-file "$WORK/empty.env" \
    -f "$DEPLOY/edge/tests/compose.stub.yml" -f "$DEPLOY/edge/compose.edge.yml" "$@"
}

cleanup() {
  status=$?
  compose down --volumes --remove-orphans --timeout 2 >/dev/null 2>&1 || true
  ids="$("$DOCKER" ps -aq --filter "label=etchbi-edge-test=$PROJECT" 2>/dev/null || true)"
  while IFS= read -r id; do
    if [ -n "$id" ]; then "$DOCKER" rm -f "$id" >/dev/null 2>&1 || true; fi
  done <<< "$ids"
  rm -rf "$WORK"
  left="$("$DOCKER" ps -aq --filter "label=com.docker.compose.project=$PROJECT" 2>/dev/null || true)"
  [ -z "$left" ] && echo "cleanup: project $PROJECT and $WORK removed" \
    || echo "cleanup: containers left for $PROJECT: $left"
  exit "$status"
}
trap cleanup EXIT INT TERM

free_port() {
  "$PYTHON" -I -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])'
}
ETCHBI_PORT="$(free_port)"
ETCHBI_EDGE_HTTPS_PORT="$(free_port)"
ETCHBI_EDGE_HTTP_PORT="$(free_port)"
export ETCHBI_PORT ETCHBI_EDGE_HTTPS_PORT ETCHBI_EDGE_HTTP_PORT
export ETCHBI_EDGE_PUBLIC_ORIGIN="https://localhost:$ETCHBI_EDGE_HTTPS_PORT"

echo "== certificates (generated, valid one day)"
mkdir -p "$WORK/certs"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj "/CN=EtchBI edge test CA" \
  -keyout "$WORK/ca.key" -out "$WORK/ca.pem" \
  -addext "basicConstraints=critical,CA:TRUE" \
  -addext "keyUsage=critical,keyCertSign,cRLSign" 2>/dev/null
openssl req -newkey rsa:2048 -nodes -subj "/CN=localhost" \
  -keyout "$WORK/certs/privkey.pem" -out "$WORK/server.csr" 2>/dev/null
cat >"$WORK/server.ext" <<'EOF'
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=DNS:localhost,DNS:edge,IP:127.0.0.1
authorityKeyIdentifier=keyid:always
subjectKeyIdentifier=hash
EOF
openssl x509 -req -in "$WORK/server.csr" -CA "$WORK/ca.pem" -CAkey "$WORK/ca.key" \
  -CAcreateserial -days 1 -extfile "$WORK/server.ext" -out "$WORK/certs/fullchain.pem" 2>/dev/null
chmod 644 "$WORK/certs/fullchain.pem"
chmod 600 "$WORK/certs/privkey.pem"
export ETCHBI_EDGE_CERT_DIR="$WORK/certs" EDGE_TEST_CA="$WORK/ca.pem"

echo "== overlay on the real install file keeps the API on loopback"
ETCHBI_BIND_HOST=0.0.0.0 "$DOCKER" compose --project-name "$PROJECT-config" \
  --project-directory "$DEPLOY" --env-file "$WORK/empty.env" \
  -f "$DEPLOY/docker-compose.yml" -f "$DEPLOY/edge/compose.edge.yml" \
  config --format json >"$WORK/merged.json"
"$PYTHON" -I - "$WORK/merged.json" <<'EOF'
import json, sys
c = json.load(open(sys.argv[1]))["services"]
api = [(p.get("host_ip"), p.get("target")) for p in c["api"]["ports"]]
assert api == [("127.0.0.1", 8000)], api
assert "ports" not in c["worker"] and "ports" not in c["postgres"], "only api and edge publish"
assert c["api"]["environment"]["ETCHBI_COOKIE_SECURE"] == "true"
assert c["api"]["environment"]["ETCHBI_PUBLIC_APP_URL"].startswith("https://")
assert {p["target"] for p in c["edge"]["ports"]} == {80, 443}
print("  ok   api published on 127.0.0.1:8000 only, even with ETCHBI_BIND_HOST=0.0.0.0")
print("  ok   secure cookies and the HTTPS public origin are set")
EOF
if "$DOCKER" compose --project-directory "$DEPLOY" --env-file "$WORK/empty.env" \
  -f "$DEPLOY/docker-compose.yml" config --format json \
  | "$PYTHON" -I -c 'import json,sys; sys.exit("edge" in json.load(sys.stdin)["services"])'; then
  echo "  ok   the default install file has no edge"
else
  echo "  FAIL the default install file has an edge"; exit 1
fi

echo "== start project $PROJECT (api stub on 127.0.0.1:$ETCHBI_PORT, edge on 127.0.0.1:$ETCHBI_EDGE_HTTPS_PORT)"
compose up -d --quiet-pull >/dev/null
for _ in $(seq 1 60); do
  if curl -fsS --cacert "$EDGE_TEST_CA" "https://localhost:$ETCHBI_EDGE_HTTPS_PORT/health" >/dev/null 2>&1; then
    break
  fi
  sleep 0.5
done
compose exec -T edge nginx -t -q

export EDGE_TEST_DOCKER="$DOCKER" EDGE_TEST_PROJECT="$PROJECT" EDGE_TEST_DIR="$TESTS"
export EDGE_TEST_NETWORK="${PROJECT}_default"
export EDGE_TEST_COMPOSE
EDGE_TEST_COMPOSE="$(printf '%s\x1f' "$DOCKER" compose --project-name "$PROJECT" \
  --project-directory "$DEPLOY" --env-file "$WORK/empty.env" \
  -f "$DEPLOY/edge/tests/compose.stub.yml" -f "$DEPLOY/edge/compose.edge.yml")"
EDGE_TEST_COMPOSE="${EDGE_TEST_COMPOSE%$'\x1f'}"
# An address of this machine on its default route, to try the API port from outside loopback.
EDGE_TEST_LAN_ADDRESS="$("$PYTHON" -I -c 'import socket
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
try:
    s.connect(("192.0.2.1", 9))  # UDP connect sends nothing; it only picks the route.
    print(s.getsockname()[0])
except OSError:
    pass' 2>/dev/null || true)"
export EDGE_TEST_LAN_ADDRESS

"$PYTHON" -I "$TESTS/edge_check.py" suite
