# EtchBI

EtchBI turns business data into interactive Reports. Connect PostgreSQL or StarRocks, import a worksheet, CSV, TSV or digital PDF, or open an approved Report offline. With a model configured, ask questions in plain language, keep Answers and edit Reports by conversation. Saved queries and Report controls run without a model call.

## Choose a starting point

| Your access | First step |
|---|---|
| Managed Claude Code with an existing read tool | Use the [in-session prompt](deploy/claude-code-report.md#stay-in-the-approved-session). No new server, software or credentials required. |
| Permission to export aggregates | Open a [portable Report](deploy/claude-code-report.md#open-an-approved-snapshot-offline) locally. The viewer works offline. |
| An approved EtchBI workspace | Follow the [data source guide](deploy/data-sources.md) for files, live databases, setup and refresh. |
| A company team | Use the [admin pilot guide](deploy/company-pilot.md) to set up access, publish the first Report, test a recovery and decide whether the deployment meets your requirements. |
| ChatGPT, Claude, Codex or Claude Code | Open **Workspace menu → Connect an assistant**. Follow the [personal connector guide](deploy/mcp-connector.md) and ask a normal business question. |

A connected assistant uses its own model. EtchBI can return a published Report, run an approved calculation or create a private draft depending on your permissions.

## Install

On macOS or Linux, run this command in a terminal with Docker and Compose v2 installed (OrbStack, Docker Desktop or Docker Engine).

```sh
curl -fsSL https://rafaelmocelin.github.io/etchbi/install.sh | sh
```

To inspect the [installer](https://rafaelmocelin.github.io/etchbi/install.sh) first, use this variant. Quitting `less` starts the install.

```sh
f=$(mktemp) && curl -fsSL https://rafaelmocelin.github.io/etchbi/install.sh -o "$f" && less "$f" && sh "$f"; rm -f "$f"
```

You need network access and permission to run Docker without `sudo`. The installer needs no Git or admin rights. A model key is optional. Install `cosign` 2.x, `jq` and `bash` for automatic verification of the release signature and software bill of materials (SBOM) when `cosign.pub` is published.

The installer checks Docker and offers to start OrbStack or Docker Desktop on macOS. It pulls the image by its pinned digest and finds a free port on `127.0.0.1` starting at 8000. All install methods default to the Compose project `etchbi-install`. If you already use that project, [back it up](deploy/backup-restore.md) first because the installer reuses its volumes.

### Manage your install

The installer saves settings in `~/.etchbi` and puts `etchbi` in `~/.local/bin`. If that directory is missing from your `PATH`, run the export command the installer prints.

| Command | What it does |
|---|---|
| `etchbi start` | Start EtchBI. |
| `etchbi stop` | Stop EtchBI and keep your data and secrets. |
| `etchbi restart` | Stop and start EtchBI. |
| `etchbi status` | Show the version, address and service health. |
| `etchbi open` | Open EtchBI in your browser. |
| `etchbi logs` | Show service logs. |
| `etchbi update` | Install the latest release. Back up first. |
| `etchbi doctor` | Check Docker, Compose, the configured port and service health. |
| `etchbi uninstall` | Remove the containers but keep the volumes and `~/.etchbi/.env`. |
| `etchbi uninstall --purge` | Permanently delete both volumes, local settings and the command after confirmation. |

### First run

The installer opens your browser when EtchBI passes its health check. You can explore the sample Report without a model key.

1. **Create the first Admin.** A new install opens the setup page. Enter a workspace name, your name, an email address and a password of at least 12 characters. This creates the Admin account and the workspace. Do this before anyone else can reach the address, because whoever completes setup first owns the install.
2. **Choose Set up later.** Setup offers to connect a model. **Set up later** skips it, and you can add one in Workspace settings. The step does not appear if you already gave the install a usable model key.
3. **Explore the sample.** EtchBI opens the **Sample performance report** after setup. You can also pick it from **Datasets → Daily KPIs → Reports**. Change **Period** to explore four views of synthetic affiliate KPIs for August 2026. No model call is made. If the Datasets page is empty, choose **Try the sample dataset**.
4. **Restart and check.** Run `etchbi restart`, then `etchbi status`. Once the API is healthy, reload the Report at the address shown. Your account and data persist in Docker volumes. A signed-out browser should show the sign-in page instead of setup, and a signed-out request to `/api/auth/session` should return `401`.
5. **Add your own data.** In **Datasets → New dataset**, choose **Import a file** for a snapshot. For a live source, add a dedicated read-only account in **Connections**, then select a table or view and follow the Configurator, which needs a model. See the [data source guide](deploy/data-sources.md) for permissions and limits.

The install also serves the offline kit at `/etchbi-offline.zip` and the viewer at `/etchbi-report.html` without a workspace login. The kit includes only the viewer, instructions, license and a fictional example.

### Install a release image by digest (manual)

Use the source checkout that matches the release so the Compose file and image agree. Run the commands from the repository root.

Get the image digest from the [release notes](https://github.com/rafaelmocelin/etchbi/releases) and the public signing key from a channel you trust. Follow [release image verification](deploy/release-verification.md) to check the signature and SBOM of one exact digest. It needs `cosign` and `jq`. After it passes, put that same reference in `deploy/.env` as `ETCHBI_IMAGE=ghcr.io/rafaelmocelin/etchbi@sha256:<digest>`. The release image supports native `linux/amd64` and `linux/arm64`. Docker selects the host platform automatically, including on Apple Silicon. Start without building.

```bash
docker compose -f deploy/docker-compose.yml pull --policy always api
docker compose -f deploy/docker-compose.yml up -d --no-build
```

A tag such as `latest` can move and is not a verified install. Check `docker compose -f deploy/docker-compose.yml ps` and open `http://localhost:8000` once the API is healthy.

### Build from a source checkout

You need Git and Docker with Compose v2. The build downloads base images and locked packages.

Clone [EtchBI](https://github.com/rafaelmocelin/etchbi) or use your existing checkout. Run every command below from the repository root.

```bash
docker compose -f deploy/docker-compose.yml up -d --build
docker compose -f deploy/docker-compose.yml ps
```

`--build` builds `etchbi:local` from this checkout. Compose uses your local application image on future starts. Git ignores any settings you save in `deploy/.env`.

Remove any release image and platform settings before switching to a source build. The first start runs database migrations, so the page does not answer until they finish. `ps` shows when the api is healthy. Then open `http://localhost:8000`.

To use another host port, add `ETCHBI_PORT=8080` to `deploy/.env`, run the `up` command again and open `http://localhost:8080`.

For either checkout method, run `docker compose -f deploy/docker-compose.yml down` to stop and keep your data. Start again with `up -d`. Adding `-v` to `down` permanently deletes both volumes, including generated secrets.

### Network access

The install binds to `127.0.0.1` by default. Finish setup locally before opening access to a team. If your proxy runs on another host, set `ETCHBI_BIND_HOST` to the approved host IP and restrict access to the proxy. Use HTTPS and secure cookies for team access, and set `ETCHBI_PUBLIC_APP_URL` to the address people use. Review [Docker's port publishing guidance](https://docs.docker.com/engine/network/port-publishing/) for your network and Docker version.

For two installations on the same computer, use separate browser profiles or different hostnames. Browsers share cookies across ports on the same host. Use a distinct Compose project and port for each copy. [See the recovery example](deploy/backup-restore.md#3-check-access-before-reopening).

## Accounts and permissions

There is no public sign-up. The first Admin is created on the setup page. Everyone else joins through an invitation that an Admin creates in **Workspace settings → Invite member**. EtchBI shows an invitation link and sends no email, so deliver it privately. It expires after 7, 14 or 30 days and can be revoked.

| Role | Can |
|---|---|
| **Admin** | Manage members, Connections, Datasets and definitions. Read all of the workspace's content, including traces and the audit log. |
| **Member** | Use granted Datasets, keep Answers and build or share Reports. |
| **Viewer** | Read Reports and Datasets they have been given access to. No chat or editing. |

Members and Viewers also need a per-Dataset grant. **View** and **Chat** are separate. A named viewer of a private Report needs Dataset access, while a workspace share link opens the publication for any signed-in member who has it. See the [product specification](docs/product.md#sharing-and-export).

Choose a password of at least 12 characters when creating the first Admin or accepting an invitation to create an account. Spaces count. If you already have an account, use your current password to accept an invitation or join while signed in.

After five failed password or code checks for the same email within a minute, EtchBI pauses further checks for the rest of that window. Sign-in and invitation acceptance share the limit across workspaces. Wait for the time shown, then try again. Retrying during the pause does not extend it.

Open **Account security** in the workspace menu to change your password or add an authenticator. Save your backup codes before leaving setup. At sign-in, your last backup code lets you get a new set. After 12 incorrect authenticator codes in 24 hours, use a backup code or wait. Use **Forgot password?** with a one-time code from your installation operator. A reset preserves the authenticator. See [account protection and recovery](deploy/account-recovery.md).

- Changing credentials ends all your browser sign-ins and assistant connections.
- Protect shared installs with network access controls. The [optional HTTPS proxy](deploy/edge/README.md) adds limits across accounts. Create the first Admin before enabling network access.
- There is no SSO, SCIM, organization-wide MFA requirement, custom role or row or column level security.

## Model providers and costs

EtchBI does not include model access, and it has no billing, usage limit or spending cap. You use your own provider account and pay its charges. Set spending limits with the provider.

The install default is GPT-6.1 Sol (`openai/gpt-6.1-sol`) at low effort through the Opper gateway. `ETCHBI_LLM_PROVIDER` can select Bedrock. Each workspace can also choose a provider in Workspace settings, including OpenAI, Azure OpenAI, OpenRouter, Ollama, vLLM and other OpenAI-compatible endpoints. The OpenAI-compatible presets include Anthropic and Gemini. Behavior differs between models. Test yours on your own questions.

Chat questions, the Configurator, building or changing a Report by conversation, **Update reading** and model checks call the model. The sample Report, file import, saved-query refresh, filters and period changes do not. A connected assistant uses its own plan. EtchBI records each model call with its tokens and an estimated cost where the provider reports usage. Your provider's invoice determines the charge.

Questions, schema details, samples and query results can reach the provider. Read [provider data flow](docs/provider-data-flow.md) before using sensitive data.

## Limitations

- **Answers can be wrong.** A model writes them. EtchBI blocks unsafe SQL and SQL that fails; it does not check that the text is correct. Verify consequential figures against the source.
- **One Dataset is one table or view.** Define joins in a view at the source. There are no cross-Dataset Reports.
- **PostgreSQL and StarRocks only** for live Connections. StarRocks SQL checks give a weaker guarantee than PostgreSQL's, as described in the [threat model](docs/threat-model.md#sources-and-sql).
- **Desktop browsers only**, 1440 x 900 and up.
- **No independent security review** has been completed.
- **Human first-use testing is pending.** We have completed 0 of 5 planned first-time sessions. Automated checks cover the sample flow.

### Measured timing

These are historical measurements from 16 December 2026. They are not a prediction for your install and say nothing about accuracy on your data. They used GPT-6.1 Sol through Opper at low effort, Answer instructions v6, a generated table of 5,674 rows, and a local API and worker on a computer that was also running other checks. Provider load affects every figure.

Median wall time for 39 single questions per condition. The two direct columns query the database with the same model and short instructions, without EtchBI.

| Engine | Direct, schema only | Direct, with definitions | EtchBI |
|---|---:|---:|---:|
| PostgreSQL | 13.2 s | 11.5 s | 19.5 s |
| StarRocks | 12.2 s | 11.6 s | 20.5 s |

EtchBI was slower than the direct model. The project's target of a chat median within 1.5 times the direct model with definitions was **missed**. A separate study that alternated the order of the runs, using earlier instructions, measured 1.57 times on PostgreSQL and 2.16 times on StarRocks. In that study, four Reports of four views each took 31.9 to 45.2 seconds, within a 90-second target. It was not repeated with v6.

## Configuration

All settings are optional. With none set, the install starts, generates its secrets, and runs without a model key until you add one.

| Variable | Default | What it does |
|---|---|---|
| `ETCHBI_BIND_HOST` | `127.0.0.1` | Host IP for the published web port. |
| `ETCHBI_PORT` | `8000` | Host port for the web app. The container always listens on 8000. |
| `ETCHBI_PLATFORM` | host architecture | Optional platform override for the application image. Leave unset for native builds and releases. |
| `ETCHBI_IMAGE` | `etchbi:local` | Use a local name for a source build or a verified release digest for an image install. |
| `ETCHBI_PUBLIC_APP_URL` | `http://localhost` with `ETCHBI_PORT` | Browser address for invitations, Report links and assistant results. Set the externally used HTTPS address before sharing through a proxy. |
| `ETCHBI_COOKIE_SECURE` | `false` | Marks session cookies Secure. Set `true` when the app is served over HTTPS, for example behind a reverse proxy. Keep `false` for http://localhost. |
| `ETCHBI_SESSION_SECRET` | generated | Signs session cookies. Leave unset. Changing it signs everyone out. |
| `ETCHBI_SESSION_HOURS` | `12` | Maximum hours from browser sign-in. Choose 1 to 720. Switching workspaces keeps the original deadline. |
| `KMS_MASTER_KEY` | generated | Encrypts stored database passwords, model keys and authenticator secrets. Leave unset. Changing it makes stored secrets unreadable. |
| `LOG_LEVEL` | `INFO` | Log level for the api and worker. |
| `ETCHBI_MIGRATE_ON_START` | `1` | Runs database migrations before the api starts. Leave at `1`. |
| `ETCHBI_MODEL_CHECK_SETUP_ON_START` | `1` | Loads the built-in sample data on start. A failure logs a warning and the start continues. |
| `ETCHBI_LLM_PROVIDER` | `opper` | Install default model provider: `opper` or `bedrock`. Each workspace can set its own provider in Workspace settings. |
| `ETCHBI_MODEL_PROVIDER_LOCKED` | `false` | `true` makes every workspace use the install's provider. |
| `ETCHBI_MCP_OAUTH_ORIGIN` | empty | HTTPS origin that enables assistant sign-in. See the [connector guide](deploy/mcp-connector.md#operator-setup). |
| `ETCHBI_MCP_OAUTH_CLIENTS` | `chatgpt` | Assistant clients allowed to sign in: `chatgpt`, `claude` or both. |
| `OPPER_API_KEY`, `OPPER_PROJECT_ID` | empty | Opper credentials. |
| `ETCHBI_OPPER_MODEL_ID`, `ETCHBI_OPPER_FAST_MODEL_ID` | `openai/gpt-6.1-sol` | Opper model IDs. |
| `ETCHBI_OPPER_REASONING_EFFORT` | `low` | Reasoning effort for the Opper model. |
| `AWS_REGION` | `us-east-1` | AWS region for Bedrock. |
| `BEDROCK_ACCESS_KEY_ID`, `BEDROCK_SECRET_ACCESS_KEY`, `BEDROCK_SESSION_TOKEN` | empty | Bedrock keys. Leave empty to use the AWS default credential chain. |
| `BEDROCK_RUNTIME_ENDPOINT` | empty | Bedrock runtime endpoint. |
| `ETCHBI_BEDROCK_MODEL_ID` | empty | Bedrock model ID. Required when `ETCHBI_LLM_PROVIDER=bedrock`. |

For a guided install, edit `~/.etchbi/.env` and run `etchbi stop` followed by `etchbi start`.

For a checkout, Compose reads `deploy/.env` automatically. Add or edit lines there, using [the example file](deploy/.env.example) as the list of settings, then apply them:

```bash
docker compose -f deploy/docker-compose.yml up -d
```

To use a file somewhere else, pass it with `--env-file` on every command:

```bash
docker compose -f deploy/docker-compose.yml --env-file /path/to/etchbi.env up -d
```

Do not commit `deploy/.env`. It is listed in `.gitignore`, but it can hold your keys.

## Protect request logs

The packaged API records the HTTP method, registered route template and
response status. Requests that stop before routing, including early access
denials, have no template. The access log uses `<unrouted>` for those
requests. The Workspace audit log records administrative changes separately.

An invitation can carry a token in the query string. A Report link can
carry one in the path. Configure any proxy, hosting platform, forwarding
service and tracing agent to omit raw URLs, query strings, headers and
bodies from logs. If you run a different ASGI server, disable its raw
access log. Use a disposable test invitation to check every layer without
copying the token into an incident ticket. Follow the
[OWASP logging guidance](https://cheatsheetseries.owasp.org/cheatsheets/Logging_Cheat_Sheet.html).

When upgrading a shared installation, review access to earlier logs and
backups with your administrator. Revoke and replace any live invitations
or share links that were exposed. Treat historical logs according to
your organization's retention and incident response procedures.

## Data and backups

EtchBI keeps its data in two Docker volumes:

- The database volume holds users, workspaces, Connections, Datasets, conversations, cached results, Reports and Kept Answers. **It also holds approved file rows, private schemas, database roles and grants.** EtchBI queries connected databases in place. Their samples and results can still appear in stored content. Treat backups as sensitive.
- The secrets volume. It holds `KMS_MASTER_KEY` and `ETCHBI_SESSION_SECRET`, generated on the first start.

Compose names volumes after the project, which the compose file sets to `etchbi-install`. To list the real names:

```bash
docker volume ls --filter name=etchbi-install
```

The names are `etchbi-install_postgres_data` and `etchbi-install_etchbi_secrets`.

Use the [cold backup and restore guide](deploy/backup-restore.md) before upgrading. It stops this project's services, saves both volumes in private storage and verifies the pair in a separate recovery project. Keep the secrets archive separate from the database archive. Together they hold everything. Recheck any access removed since the backup before putting a recovered copy back online.

Do not lose the secrets volume. If you keep the database but lose the secrets, the next start generates new keys. Stored database passwords, model keys and authenticator secrets can no longer be decrypted. Reconnect each Connection and enter each model key again. Everyone is also signed out.

### Upgrade

Earlier versions could accept an empty password for an invited account. Empty passwords can no longer sign in. Older nonempty passwords still work. If you suspect an account had an empty password, restrict access and review that account's memberships and recent activity. An upgrade alone leaves existing sessions in place. Use [account recovery](deploy/account-recovery.md) to replace an unusable password and end prior access. Stop older API versions before migrating.

Back up first. For a guided install, run `etchbi update`. For a source build, get the newer source and rebuild:

```bash
git pull
docker compose -f deploy/docker-compose.yml up -d --build
```

For a manual digest install, verify the new digest, replace `ETCHBI_IMAGE` in `deploy/.env`, check out the matching source and repeat the pull and start commands above.

Migrations run when the api starts. There is no tested downgrade. To go back, restore the backup into an install running the earlier version.

The image runs as a non-root user (uid and gid 10001). A secrets volume created by an older image that ran as root is owned by root, and the new image stops with an error saying so. Fix it once with `docker run --rm -v etchbi-install_etchbi_secrets:/v alpine chown -R 10001:10001 /v`, then start again. A fresh install needs nothing.

### Reset

For a guided install, `etchbi uninstall --purge` permanently removes the data, secrets, settings and CLI. Run the installer again to start fresh.

To erase a checkout install and return to the setup page:

```bash
docker compose -f deploy/docker-compose.yml down -v
```

**Warning:** `down -v` deletes both volumes. All workspaces, Connections, Reports, Kept Answers and generated secrets are gone, and this cannot be undone. Without `-v`, `down` removes the containers and keeps the data. A reset does not recover a forgotten password without losing everything else.

## Security and contributing

See [Security](SECURITY.md) and [Contributing](CONTRIBUTING.md).

## License

EtchBI is licensed under the [GNU Affero General Public License v3.0](LICENSE) (AGPL-3.0).

## Development

The model writes each Answer. EtchBI formats, saves and shares it. See the [product specification](docs/product.md) and [architecture](docs/architecture.md) for the live, file and offline paths.

### Quickstart

The development stack is separate from the install above. It needs Git, Docker, Node.js 22 and pnpm. It runs in development mode, which accepts a built-in identity and published default keys and publishes database ports. **Never expose it to a network or put real data in it.**

1. Optionally copy `.env.example` to `.env` to override local defaults. The example turns on a fake model (`ETCHBI_MODEL_FAKE=1`) and a built-in sign-in identity. Remove those lines to test real model behavior or sign-in.
2. Run `make dev`.
3. Open `http://localhost:5173` for the app.
4. Confirm the backend health endpoint at `http://localhost:8000/health`.
5. Open `http://localhost:5173/health` for the design-token smoke route.
6. Sign in with `admin@etchbi.local` / `bootstrap` when running the real session flow locally.

If port `8000` is already in use, run `API_PORT=8001 make dev` and use `http://localhost:8001/health` for the API.

### Local Stack

- `postgres` on `:5432` stores EtchBI metadata.
- `sample-postgres` on `:5433` exposes the seeded sample dataset used by smoke flows.
- `api` runs `python -m backend.cli api`.
- `worker` runs `python -m backend.cli worker` and processes profiling, purge, drift, pin-refresh, and dashboard tile-build jobs (writing a heartbeat each loop).
- `frontend` runs Vite on `:5173`.

### Common Commands

- `make dev` starts Docker services and the Vite dev server.
- `make offline-report` builds the local viewer and kit in `frontend/dist` after `pnpm --dir frontend install --frozen-lockfile`. It needs Node.js, pnpm and Python 3.
- `make migrate` applies Alembic migrations to the metadata database.
- `make seed-sample-db` seeds the sample customer database helpers.
- `make e2e-smoke` runs the scripted end-to-end acceptance path.
- `make test` runs backend pytest and frontend vitest (hermetic, no live model). The backend tests need the local database prepared by `make test-db-prepare`, which `make test` runs first.
- `make test-starrocks` checks native StarRocks queries, roles, filters and timeouts with Docker Compose and uv. It downloads the pinned test image on first use, needs free loopback port 59030 and removes the disposable service on exit. No model or database credentials are needed. Set the repository Actions variable `ETCHBI_STARROCKS_DRIVER_TEST=1` to include it in backend CI.
- `python -m backend.cli control-arm run` runs the benchmark (the direct model beside EtchBI) on `daily_kpis`. It needs your own database copy and paid model access; see `python -m backend.cli control-arm run --help`.
- `make e2e-ux` runs offline browser scenarios. `make e2e-ux-api` also needs a migrated, disposable metadata database.
- `make lint` runs backend ruff/mypy and frontend eslint/TypeScript.
- `make fmt` formats backend Python with ruff and frontend files with Prettier.
- Frontend release check: `pnpm --dir frontend build` (`tsc -b && vite build`) — this is what CI and the Docker image run, and `tsc --noEmit` does not substitute for it.

### Architecture

- `backend/` contains the FastAPI app, auth/session middleware, agent controllers, storage/query layers, access control, drift detection, deterministic pin refresh, sharing, the Postgres-backed worker queue, and the evaluation harness (`evaluation/`).
- `frontend/` contains the React app with slice-oriented features, each redesigned surface pairing a pure derivation module with a presentational page.
- `shared/` contains cross-language contracts such as SSE event names, capabilities and widget fixtures.
- `infra/` contains the sample database, the `e2e_smoke.py` acceptance runner, and `seed_demo_jobs.sql`.
- `docs/` holds product and architecture documentation.

### References

- [Product specification](docs/product.md) and [architecture](docs/architecture.md).
- [Domain glossary](CONTEXT.md).
