# Back up and recover a Docker installation

Use a scheduled maintenance window. These Bash examples assume the
[standard Compose installation](docker-compose.yml), locally generated
keys and PostgreSQL 16 on the same platform. Use the same Docker context,
application build, PostgreSQL image and configuration throughout. Run
from the repository root. Check image versions before any upgrade.

For external databases, externally supplied keys, a remote Docker
engine or a different deployment, include those dependencies in the
organization’s own recovery plan. External source databases are never
copied into this backup. A backup may still contain extracts, queries,
messages, cached results and authentication data.

Do not downgrade an installation in use. Removing the authenticator
tables disables second factors. Removing credential versions can make
revoked sign-ins valid again. Migrations 0081 and 0080 refuse rollback
when they would discard this state or a reset record. Stop the API and
worker before a migration. If rollback is refused, keep the compatible
application version and restore an isolated backup for investigation.
Never delete security records to force a downgrade.

A restore can bring back earlier passwords, authenticator keys, unused
reset codes, backup codes, sessions and assistant grants. Keep the restored
service isolated until you reconcile changes and revoke stale access.
Rotate the session secret to end old browser sign-ins. That rotation alone
does not remove assistant grants or reset codes. Keep the matching master
key for the encrypted credentials and [authenticator setup](account-recovery.md).

## 1. Stop writes and keep a matched pair

Confirm the project name with `docker compose ls`. Use private encrypted
storage outside this checkout. Set `BACKUP` to a new directory, retain
the hashes with the backup inventory, and keep the two archives under
separate access controls. A checksum detects changes only when the
inventory itself is trusted. Keep the source running after this step.

```bash
export SOURCE_PROJECT=etchbi-install
export BACKUP="$HOME/etchbi-backups/$(date -u +%Y%m%dT%H%M%SZ)"
(
  set -eu
  umask 077
  mkdir -p "$(dirname "$BACKUP")"
  mkdir "$BACKUP"
  source_stack() { docker compose -f deploy/docker-compose.yml -p "$SOURCE_PROJECT" "$@"; }
  for service in api worker postgres; do
    id=$(source_stack ps -q "$service")
    test -n "$id"
    docker inspect -f '{{.Image}}' "$id" > "$BACKUP/$service.image"
  done
  for key in postgres_data etchbi_secrets; do
    owner=$(docker volume inspect -f '{{index .Labels "com.docker.compose.project"}}' "${SOURCE_PROJECT}_$key")
    test "$owner" = "$SOURCE_PROJECT"
  done
  trap 'source_stack start' EXIT
  source_stack stop
  for key in postgres_data etchbi_secrets; do
    volume="${SOURCE_PROJECT}_$key"
    running=$(docker ps -q --filter "volume=$volume")
    test -z "$running"
    docker run --rm --network none -v "$volume:/v:ro" postgres:16 \
      tar -czf - -C /v . > "$BACKUP/$key.tgz"
    gzip -t "$BACKUP/$key.tgz"
  done
  (cd "$BACKUP" && shasum -a 256 *.tgz *.image > SHA256SUMS)
)
```

Confirm both services and the database restarted. If interrupted,
inspect `docker compose -p "$SOURCE_PROJECT" -f deploy/docker-compose.yml ps`.
Never proceed with an incomplete backup. Use your organization’s secure
transfer, retention and deletion policies. See the
[PostgreSQL backup procedure](https://www.postgresql.org/docs/16/backup-file.html)
and [Docker volume guide](https://docs.docker.com/engine/storage/volumes/).

## 2. Restore to a new project first

Stage both archives and the trusted inventory in `$BACKUP` on an isolated
recovery system. Restrict outgoing traffic before starting a copy. A
worker can resume jobs. Keep the original volumes untouched. Choose a
new project name and a free loopback port. Use the original EtchBI image
tag or a local tag for that exact build. The check below also verifies
the running image IDs against the inventory. These examples assume a
clean shell without application, provider or credential overrides. The
recovery commands ignore `deploy/.env`, so set `ETCHBI_IMAGE` below.

```bash
export COPY_PROJECT=etchbi-recovery-$(date -u +%Y%m%d%H%M%S)
export ETCHBI_PORT=18090
export ETCHBI_BIND_HOST=127.0.0.1
# The image name the source install uses: etchbi:local for the source build in
# the README, or ghcr.io/rafaelmocelin/etchbi@sha256:<digest> for a verified release.
export ETCHBI_IMAGE=etchbi:local
# For a verified release, also export ETCHBI_PLATFORM=linux/amd64.
export ETCHBI_PUBLIC_APP_URL="http://restore.localhost:$ETCHBI_PORT"
(
  set -eu
  test "$COPY_PROJECT" != "$SOURCE_PROJECT"
  test -n "$COPY_PROJECT"
  (cd "$BACKUP" && shasum -a 256 -c SHA256SUMS)
  for key in postgres_data etchbi_secrets; do
    gzip -t "$BACKUP/$key.tgz"
    if docker volume inspect "${COPY_PROJECT}_$key" >/dev/null 2>&1; then
      echo 'Use a new recovery project.' >&2
      exit 1
    fi
  done
  recovery_stack() { docker compose --env-file /dev/null -p "$COPY_PROJECT" -f deploy/docker-compose.yml "$@"; }
  existing=$(docker ps -aq --filter "label=com.docker.compose.project=$COPY_PROJECT")
  test -z "$existing"
  recovery_stack create --no-build --pull never
  for service in api worker postgres; do
    id=$(recovery_stack ps -aq "$service")
    test "$(docker inspect -f '{{.Image}}' "$id")" = "$(cat "$BACKUP/$service.image")"
  done
  for key in postgres_data etchbi_secrets; do
    volume="${COPY_PROJECT}_$key"
    owner=$(docker volume inspect -f '{{index .Labels "com.docker.compose.project"}}' "$volume")
    test "$owner" = "$COPY_PROJECT"
    docker run --rm -i --network none -v "$volume:/v" postgres:16 \
      sh -ec 'test -z "$(ls -A /v)" && tar -xzf - -C /v' < "$BACKUP/$key.tgz"
  done
  recovery_stack up -d --no-build --pull never --wait --wait-timeout 240
)
```

If a test fails, leave the source alone. Resolve the error and retry
with a new empty destination. Starting with missing keys generates new
ones and leaves encrypted Connection passwords and API keys unreadable.

## 3. Check access before reopening

Use the recovery address in `ETCHBI_PUBLIC_APP_URL`. The example assumes
the browser resolves `restore.localhost` to loopback and the original
installation uses a different hostname. Otherwise use a separate
browser profile and an address that resolves on that machine.
[Cookies are shared across ports](https://datatracker.ietf.org/doc/html/rfc6265#section-8.5).
A restored copy with the same signing key may accept the original
session. A fresh install with its own key can sign the first one out.
Check access independently on each host.

The backup includes the sign-outs, user roles, invitations and
assistant grants recorded at backup time. Later removals are absent.
Before reconnecting a recovered workspace, reconcile changes since
the backup. Give the recovery API and worker the same fresh
`ETCHBI_SESSION_SECRET` through your secret manager to end earlier
browser sessions. Keep the restored `KMS_MASTER_KEY` for saved
connections. Review and revoke obsolete assistant access separately.

1. Check the API and worker, then verify an anonymous request to
   `/api/auth/session` returns 401. Confirm that sign-in opens the old
   workspace and does not ask for a new owner.
2. Compare a known Report, its published version, filtered results,
   definitions, a previously allowed reader and a revoked reader. Confirm
   a saved Connection still works against an approved test source. Check
   a file refresh and verify the original did not change.
3. Reconcile access, invitations, assistant grants and sessions against
   changes **since the backup**. Recovery can bring back access removed
   after the snapshot. Revoke or rotate as appropriate before opening
   the service. Review pending jobs, destinations and model settings.
4. Record the recovery point, elapsed time and discrepancies. Return
   traffic to only one verified installation. Secure or retire the test
   copy according to the organization’s data policy.

Rehearse this on your own deployment. External source recovery, secret
rotation, failover routing and company recovery objectives are not covered
by these steps.
