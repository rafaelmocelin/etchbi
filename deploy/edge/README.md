# Optional TLS edge

Use this edge when people reach a shared EtchBI installation over a network.
It terminates TLS in front of the API and limits sign-in traffic before it
reaches EtchBI. A single-person installation on `localhost` does not need it.
The default `deploy/docker-compose.yml` is unchanged and starts no edge.

The proxy uses nginx.

- **TLS only.** HTTPS on port 443 with TLS 1.2 or 1.3. Port 80 answers with a
  redirect and never forwards a request. Responses carry
  `Strict-Transport-Security`.
- **The API stays on loopback.** The overlay publishes the API port on
  `127.0.0.1` only, even if `ETCHBI_BIND_HOST` is set. The edge reaches the
  API over the Compose network.
- **Credential limits.** Every `POST`, `PUT`, `PATCH` or `DELETE` under
  `/api/auth/` or `/api/setup` counts as credential traffic. This covers both
  sign-in paths, password reset, first-Admin setup and every account
  security change, including routes added later under those prefixes. The
  exceptions are
  `logout`, `switch-workspace`, `assistant-consent`, `mcp-tokens` and
  `invitations/accept-authenticated`. Matching uses the normalized path,
  ignoring letter case and a trailing slash.
- **Two independent budgets.** One applies to each client address, across
  every email address it tries. The other applies to all clients together,
  so traffic spread over many addresses is also bounded. A request over
  either budget receives `429` with an integer `Retry-After`. The response
  body is the generic sign-in message and sets no cookie. The request never
  reaches the API. Other traffic is not limited.
- **No spoofed identity.** The budgets use the TCP peer address. The edge
  replaces `X-Forwarded-For`, `X-Real-IP`, `X-Forwarded-Proto` and
  `X-Forwarded-Host`, and drops `Forwarded` and `X-Forwarded-Port`.
- **Ambiguous paths are refused.** Raw paths with encoded dots, slashes,
  backslashes or NUL, `;`, repeated slashes or dot segments get `400`, so
  the edge and the API cannot read one path differently.
- **No sensitive logging.** Each access log line holds only the time,
  method, route class (`credential`, `api`, `mcp`, `discovery`, `health`
  or `ui`), status, size, duration and limit result. It records no path,
  query, header, body, cookie or client address. Request error messages are
  suppressed because nginx includes the full request line in them.
- **Streams and uploads work.** Response buffering is off for Answers,
  Configurator and MCP event streams, with a one-hour read timeout.
  Request bodies up to 12 MiB are accepted, covering the 10 MiB import limit.

The application keeps its own limit of five failed attempts per email
address per minute. It also limits six-digit verification to 12 failures
per account in a rolling day. The edge adds limits by client address and in total,
which the application cannot see.

## Requirements

- Docker Compose 2.24.4 or later, for the `!override` tag.
- A DNS name for the installation and a certificate for it. Put the full
  chain in `fullchain.pem` and the key in `privkey.pem` in one directory.
  The edge reads the directory without changing it.
- Ports 443 and 80 free on the host, or other ports you choose.

## Start

Create the first Admin using the [loopback installation](../../README.md)
before exposing any ports to the network. Anyone who reaches an unclaimed
installation could take it over. Keep the same Compose project and volumes
when adding HTTPS. Start from the repository root with the existing image.

```sh
export ETCHBI_EDGE_PUBLIC_ORIGIN=https://etchbi.example.com
export ETCHBI_EDGE_CERT_DIR=/etc/etchbi/tls
docker compose -f deploy/docker-compose.yml -f deploy/edge/compose.edge.yml up -d --no-build
```

You can put these settings in `deploy/.env`. Always pass both files when
running Compose, including `ps`, `logs`, `down` and upgrades. Relative paths
in the overlay resolve against `deploy/`.

The overlay sets `ETCHBI_PUBLIC_APP_URL` to the public origin and enables
secure cookies. To connect assistants over MCP, also set
`ETCHBI_MCP_OAUTH_ORIGIN` to the same origin. See the [connector guide](../mcp-connector.md).

Check the installation from a separate device.

```sh
curl -fsS https://etchbi.example.com/health
curl -sS -o /dev/null -w '%{http_code}\n' https://etchbi.example.com/api/auth/session  # 401
curl -sS -o /dev/null -w '%{http_code}\n' --connect-timeout 3 http://etchbi.example.com:8000/health  # fails
```

Reload the proxy after certificate replacement.

```sh
docker compose -f deploy/docker-compose.yml -f deploy/edge/compose.edge.yml exec edge nginx -s reload
```

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `ETCHBI_EDGE_PUBLIC_ORIGIN` | required | Public HTTPS origin, without a trailing slash. |
| `ETCHBI_EDGE_CERT_DIR` | required | Directory with `fullchain.pem` and `privkey.pem`. |
| `ETCHBI_EDGE_SERVER_NAME` | `_` | nginx `server_name`. `_` serves any host name. |
| `ETCHBI_EDGE_CLIENT_RATE` | `10r/m` | Credential requests per client address. |
| `ETCHBI_EDGE_CLIENT_BURST` | `10` | Extra requests a client can send at once. |
| `ETCHBI_EDGE_TOTAL_RATE` | `60r/m` | Credential requests from all clients together. |
| `ETCHBI_EDGE_TOTAL_BURST` | `30` | Extra requests all clients can send at once. |
| `ETCHBI_EDGE_RETRY_AFTER` | `60` | Seconds in `Retry-After` on an edge 429. |
| `ETCHBI_EDGE_HSTS_SECONDS` | `31536000` | `Strict-Transport-Security` max-age. Use a small value while testing. |
| `ETCHBI_EDGE_HTTPS_PORT` | `443` | Published HTTPS port. |
| `ETCHBI_EDGE_HTTP_PORT` | `80` | Published redirect port. |
| `ETCHBI_EDGE_BIND_HOST` | `0.0.0.0` | Host address for both edge ports. |
| `ETCHBI_EDGE_UPSTREAM` | `api:8000` | API address as seen from the edge. |
| `ETCHBI_EDGE_IMAGE` | pinned nginx 1.30.9 digest | nginx image. |

Rates use nginx's `limit_req` syntax. A client can send its burst plus one
request at once, then one request per rate interval. Each interval refills
one request.

With the defaults, a client can send 11 credential requests at once, then one
every six seconds. Across all clients, 31 requests can be sent at once, then
one every second. Raise the total rate for a large installation where many
people sign in at the same time, such as the start of a workday. Several
people behind one office NAT share a single client budget.

When an edge budget is exhausted, all sign-ins are refused until it refills.
Unrelated traffic and existing sessions continue. A flood can therefore
delay sign-in for everyone, but it cannot reach password checks.

## Another proxy in front

If a load balancer or CDN terminates connections in front of this edge,
every request appears to come from it, and they share one client budget.
Only then configure nginx's `real_ip` module to trust that proxy's address
range and its header. Never trust forwarding headers from arbitrary clients.

## nginx on the host

To use an nginx already installed on the server, keep the API port on
loopback, set `ETCHBI_EDGE_UPSTREAM=127.0.0.1:8000`, render the template and
include it from the `http` block.

```sh
export ETCHBI_EDGE_UPSTREAM=127.0.0.1:8000 ETCHBI_EDGE_PUBLIC_ORIGIN=https://etchbi.example.com \
  ETCHBI_EDGE_SERVER_NAME=etchbi.example.com ETCHBI_EDGE_CLIENT_RATE=10r/m ETCHBI_EDGE_CLIENT_BURST=10 \
  ETCHBI_EDGE_TOTAL_RATE=60r/m ETCHBI_EDGE_TOTAL_BURST=30 ETCHBI_EDGE_RETRY_AFTER=60 \
  ETCHBI_EDGE_HSTS_SECONDS=31536000
envsubst "$(env | sed -n 's/^\(ETCHBI_EDGE_[A-Z_]*\)=.*/${\1}/p')" \
  < deploy/edge/nginx/templates/etchbi-edge.conf.template > /etc/nginx/conf.d/etchbi-edge.conf
```

Adjust the certificate paths and listening ports in the rendered file. Copy
the `error_log` and `access_log` settings from `deploy/edge/nginx/nginx.conf`
so the server does not log request lines. The limits use the connection address at nginx. The API may see a
container network address when the proxy runs in Compose.

## Diagnosis

Inspect the proxy logs with Compose.

```sh
docker compose -f deploy/docker-compose.yml -f deploy/edge/compose.edge.yml logs edge
```

Look for `"route":"credential"` and `"limit":"REJECTED"` on the same line.
To see request errors such as an unreachable API, temporarily change
`error_log stderr crit;` to `error` in `deploy/edge/nginx/nginx.conf` and
reload. Those messages include the request line and query string. Restore
the setting after the diagnosis and remove the logs.

## Tests

`deploy/edge/tests/run.sh` runs the real overlay with a synthetic stand-in
for the API. It uses generated certificates, a temporary Compose project on
random loopback ports and pinned images. It reads no `.env` file, starts no
EtchBI database and removes everything on exit.

```sh
deploy/edge/tests/run.sh
```

It checks that the API stays on loopback with the real install file. It
checks TLS, the redirect and forwarding headers. It exhausts the per-client
budget using different email addresses and spoofed headers. It then confirms
every credential route and path variant is limited, ambiguous paths are
refused, and unrelated requests and uploads continue. Recovery is checked
after `Retry-After`. It exhausts the total budget from four containers with
separate addresses, each below its own limit. It also checks event streams,
MCP headers, a 10 MiB upload, the 12 MiB limit and the absence of
credentials in logs. Pulling the pinned images needs network access once.
