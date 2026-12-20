# Connect an assistant to EtchBI

Start in your normal chat. If your workspace already offers EtchBI, select
it, sign in and ask your question. Otherwise use the steps below. Ask the
administrator which assistants may receive the data. The assistant sees
the question, results and links. Use a personal connection for each user.

## Before the first question

1. An administrator [connects a database or imports a file](data-sources.md)
   in EtchBI. For a connected database, choose a table or view, review the
   Configurator's proposed definitions, dates, units and grain, and
   approve the Dataset. Keep database credentials in EtchBI.
2. Grant Dataset access to the people who need it. Publish or share a Report
   that a reader should be able to find. Use a dedicated reader account
   for a database connection. A command-line assistant's database tool and
   an EtchBI connection have separate permissions.
3. Configure browser links and, for hosted assistants, an approved HTTPS
   endpoint. An operator can follow [the deployment steps](#operator-setup).
   A user's CLI on the same computer can reach a local installation directly.

## Adding the connector as a member

In the **Workspace menu** at the bottom of the sidebar choose **Connect an
assistant**. Select your client. Use sign-in where available. For clients
that support a personal token, choose the smallest access level you need
and select **Create token**. Copy it once into a private credential field
or secret manager. Keep it out of chat, shell history, team settings and
shared configuration files.

| Personal access | What you can ask for | What EtchBI checks |
| --- | --- | --- |
| Read saved work only | Find Datasets and saved work, open a Kept Answer or published Report | Dataset view and access to the saved item |
| Analyze data | Also inspect fields and calculate new aggregates on one Dataset | Dataset chat for those operations |
| Analyze data and create private Reports | Also save a new refreshable private draft | Dataset chat and Report editing |

Changing or resetting your password, or enabling or disabling an authenticator,
ends your assistant grants in every workspace. Reconnect after signing in
again. See [account security](account-recovery.md).

Existing tokens default to Read. A Viewer can only choose Read. The role,
Dataset grants and current workspace still apply on every call. The
connector cannot grant access, approve definitions, edit an existing Report,
publish or share. Read can run a saved query to return current figures.
If you need a new Report, editors with Dataset chat and a workspace
model can open the Dataset and choose **Reports → New report**. In a
supported personal client, an eligible editor can also create a separate
Draft token. A Read token keeps its original limit.

Choose the access level before copying the suggested name or command.
The name includes the workspace, level and a short reference to help you
tell connections apart. Check the endpoint and account too. For example,
two teams might both call their workspace Operations. Enable only the
intended connection in this conversation.

### ChatGPT web

1. Look for a workspace plugin first. For an authorized private setup
   open **Plugins → Add → Add custom MCP server** if available. Some
   versions call these Apps. Choose a distinct name and use the HTTPS
   endpoint in the ChatGPT guide. Access varies by account and workspace
   policy. [OpenAI setup and network requirements](https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt)
2. If the guide offers sign-in, choose **OAuth**. Leave the optional client
   ID and secret empty for automatic client discovery. In a new personal
   setup review the prompt and choose **Create as a plugin**, then continue.
   An existing entry may offer **Connect**. Sign in to EtchBI if prompted.
   On **Connect ChatGPT?** check the account, workspace, server and Read
   permission. Choose **Allow read access** only for the connection you
   requested. Cancel if any detail is wrong. Switch workspaces in EtchBI
   and start again.
3. If your personal setup instead offers **API key**, choose **Bearer**
   and enter only your token in the private **Connect** dialog. Never put
   an individual's token in settings used by other people. If the host
   only offers OAuth and EtchBI sign-in is disabled, ask the operator to
   enable it. Leave anonymous access off.
4. Choose **Try in chat** or select the intended plugin in a new chat.
   Check its name in the composer. Ask a normal question. With personal
   sign-in you can read published work, inspect an interactive card when
   offered, and use **Open in EtchBI** to see the publication.
5. If the selected account or workspace changes, revoke the old connection
   in EtchBI and disconnect it in ChatGPT. To retire a personal test entry,
   choose **More actions → Disconnect**, then **Edit → More actions →
   Delete plugin** if offered. Verify the name before confirming. Reload
   the plugin list to check removal.
   Leave shared entries for the administrator.

### Claude web

1. Find an approved entry in **Plugins**. For a new personal
   [remote connector](https://claude.com/docs/connectors/custom/add-unlisted)
   choose **Add → Add custom connector**. Some versions call this
   **Connectors**. Enter the approved HTTPS server URL. Use the suggested
   name so you can recognize your workspace and access.
2. If EtchBI offers sign-in, choose **OAuth**. Keep **Claude’s OAuth
   client (CIMD)** selected when offered. Choose **Add** and **Connect** if prompted. On **Connect Claude?**
   check the account, workspace, server and Read permission. Choose
   **Allow read access** only if these match the request. Otherwise cancel
   and start again in the correct account.
3. For approved personal token access choose **API key** under **Sign-in method**
   and **Authorization: Bearer** under **Send as**. Paste only the token
   in the personal credential field. If discovery preferred OAuth, verify
   that the operator also allows personal tokens at this address before
   continuing. Never put a personal key in an organization-wide entry.
4. Select **Connect** if prompted, then **Try in chat**. The suggested
   introduction explains which work is available. Ask your own question.
   Check the name and access before allowing a connection switch.
5. To retire this connection, revoke access in EtchBI. In Claude, use
   **More actions → Remove** on that personal entry and verify its name.

### If the web client cannot connect

**Server unreachable or discovery failed.** Check the approved URL with
the operator. A local browser can reach addresses unavailable to the
assistant's servers. Verify public DNS, TLS, the 401 challenge and the
discovery routes from the intended network. A shared installation needs
a stable address. Revoke any unused personal token. Keep authentication on.

**Device permission requested.** A browser permission to reach apps
and services on your device is separate from approving Read in EtchBI.
Dismiss unexpected requests. If setup stops, ask your administrator for
the approved address and connection method. A shared deployment should
use its HTTPS app address for sign-in.

**Session ended.** Check that the EtchBI tab is signed in to the
intended account. Reconnect from your client. If you run several local
copies, give each its own browser hostname or profile. A different port
alone can still send a session cookie to both copies.

**Reconnect requested.** Check the client, account and workspace. A
revoked session needs fresh consent or a replacement personal token.
Existing replies can still show previously delivered figures. Open the
Report and sign in again if prompted to check the latest publication.

### Managed Claude Desktop

1. Choose **Claude Desktop** in EtchBI and create a personal token. On that
   computer, run `etchbi mcp-token` and paste the token at the hidden prompt.
   Running it again replaces the token for every connector using that helper.
2. In **Setup → Connectors → + Add**, set **Transport** to **Streamable HTTP**,
   **URL** to the MCP endpoint shown in EtchBI and **OAuth** to **None**.
   Paste the printed absolute path to `mcp-headers.sh` into **Headers helper script**.
   Leave inline headers empty.
3. Choose **Test connection**, set read-only tools to **allow** and write
   tools to **ask**, then select **Apply Changes**.

For Bedrock on a managed install, `etchbi aws-profile NAME` mounts the entire
`~/.aws` directory read-only in the API and worker. Use `--aws-dir PATH` for
a dedicated directory or `etchbi aws-profile --off` to disable the mount.
Run `etchbi restart` after either change.

### Claude Code and Codex

Sign in to your client. Use a secret manager to set the variable named
in your guide in the environment where you start the client. Copy the
command from EtchBI. These Bash and Zsh examples use a local installation
on port 8000. Your reference and port will differ. Preserve the single
quotes in Claude Code so the stored command contains a variable reference.

```bash
claude mcp add --transport http etchbi-operations-read-1a2b3c4d 'http://localhost:8000/mcp' \
  --header 'Authorization: Bearer ${ETCHBI_MCP_TOKEN_1A2B3C4D_READ}'

codex mcp add etchbi-operations-read-1a2b3c4d --url 'http://localhost:8000/mcp' \
  --bearer-token-env-var ETCHBI_MCP_TOKEN_1A2B3C4D_READ
```

Start a new session in that environment and check `/mcp`. Claude Code's
default local registration applies to the current project.
[Claude Code guide](https://code.claude.com/docs/en/mcp) ·
[Codex guide](https://developers.openai.com/codex/mcp)

A managed session may disallow adding tools. Continue using permitted tools
there. An authorized export and [offline viewer](claude-code-report.md)
can help with a snapshot. If exports are prohibited, keep the work in the
original session. An EtchBI connector cannot inherit a StarRocks tool, a
Bedrock login or a warehouse password from that session.

## Reading an Answer

Try “Which station handled the most parcels last weekend?” Then ask “What
percentage were late at each station? Can you show me the Report?”
Use the names, dates and measures from your own Dataset.

- A host may show text, a chart it creates, an interactive EtchBI card or
  a link. A supported MCP Apps host can display a published Report's
  returned rows inside the conversation. Select a bar to inspect values,
  switch to the table or choose another view. Unsupported charts use
  tables. A partial result carries a notice. Opening the card alone makes
  no additional database request. Ask for current figures to read again.
- The link opens EtchBI under the account signed in to that browser.
  A Viewer can open an accessible published Report. If a Kept Answer link
  shows the Viewer fallback, choose **Go to Reports**. Ask for access to
  the publication if necessary.
- With Draft access ask “Save this as a private Report and give me the
  link.” Follow the new link, check the numbers, period and visibility,
  then decide whether to publish. A link to an existing publication
  does not create a draft or share it with anyone.
- If you need to change access, revoke the old connection in **Connect an
  assistant**, reconnect and refresh the tool list. Also remove the entry
  in the host. Revocation stops new calls. The assistant may retain earlier
  conversations and returned values under its own policies.

The assistant uses its own inference plan for the conversation. These MCP
operations make no EtchBI model calls. EtchBI's built-in chat and database
Configurator use the configured workspace model.

## Operator setup

The application serves Streamable HTTP at `/mcp`. It supports both
[per-request discovery and earlier initialization](https://modelcontextprotocol.io/specification/2026-07-28/basic/versioning).
Forward `Authorization`, `Mcp-Protocol-Version`, `Mcp-Method` and
`Mcp-Name` unchanged. Keep responses private and uncached. Each request,
including `server/discover`, needs a current credential. The public
OAuth discovery documents are separate.

For the supplied Compose
stack, local Report links default to `http://localhost` and the actual
`ETCHBI_PORT`. For a shared deployment put the browser origin in
`deploy/.env` and enable secure cookies. The API and worker receive these
variables directly. This example enables both web clients on a single
HTTPS host. Migrations run when the api starts. Update all replicas before
enabling Claude.

```dotenv
ETCHBI_PUBLIC_APP_URL=https://reports.example.org
ETCHBI_COOKIE_SECURE=true
ETCHBI_MCP_OAUTH_ORIGIN=https://reports.example.org
ETCHBI_MCP_OAUTH_CLIENTS=chatgpt,claude
```

Leave `ETCHBI_MCP_OAUTH_ORIGIN` empty to disable sign-in. It takes an
HTTPS origin without a path. On a split deployment use the connector's
origin there. For one client set `ETCHBI_MCP_OAUTH_CLIENTS` to `chatgpt`
(the default) or `claude`. Removing a client suspends its grants. Revoke
any grants you want to retire permanently.
Members must reach the browser origin. The host must reach the connector
from its servers. A loopback URL in the browser is local to that computer.
Use an approved ingress or a supported enterprise tunnel. Preserve the
session secret and metadata database across API replicas. Disable bootstrap
identities. Protect the login and administrative interface independently.
Keep the internal PostgreSQL port private.

### Reverse proxy

Forward the following routes to the API. Use HTTPS with a trusted certificate.
Preserve `Authorization`, `WWW-Authenticate`, content types and redirects.
Disable response caching and buffering. Omit raw paths, query strings,
headers and bodies from proxy and trace logs. Check [request log
protection](../README.md#protect-request-logs) across every forwarding hop.
Use a read timeout of at least 60 seconds for queries. Apply request limits
at the edge. Avoid an HTML login challenge on server-to-server requests.
Browser-origin MCP calls are refused.

| Route | Access |
| --- | --- |
| `/mcp` | Authenticated server requests. Preserve POST, GET and DELETE. |
| `/.well-known/oauth-protected-resource/mcp`, `/.well-known/oauth-protected-resource`, `/.well-known/oauth-authorization-server` | Public metadata for sign-in |
| `/mcp/oauth/authorize` | GET initiates review on the application origin |
| `/mcp/oauth/token`, `/mcp/oauth/revoke` | POST form requests for the registered client |
| `/connect/assistant`, `/api/auth/assistant-consent` | Application origin only, with the user's signed-in session |

The first row alone suffices for personal Bearer clients. For sign-in
allow outbound HTTPS from the API to each enabled client document.
Only the corresponding production callback is accepted.

| Document | Callback |
|---|---|
| [ChatGPT](https://chatgpt.com/oauth/client.json) | `https://chatgpt.com/connector_platform_oauth_redirect` |
| [Claude](https://claude.ai/oauth/mcp-oauth-client-metadata) | `https://claude.ai/api/mcp/auth_callback` |

Read access expires within an hour and rotates on refresh for up to
30 days. Each approval applies only to the named assistant. It cannot
authorize model usage inside EtchBI.

From a network allowed to reach your connector, check the unauthenticated
response. Expect 401 and a Bearer challenge. An OAuth installation includes
the protected resource URL. The two metadata documents must agree with
the configured issuer and the exact HTTPS address ending in `/mcp`.

```bash
curl -i -X POST https://reports.example.org/mcp
curl -fsS https://reports.example.org/.well-known/oauth-protected-resource/mcp
curl -fsS https://reports.example.org/.well-known/oauth-authorization-server
```

If a client cannot connect, check DNS and TLS from the host's network,
the host's plan and policy, the authentication method and the exact
origin. If the connection works but a Report is missing, verify the
active workspace, Dataset grant, publication state and visibility. To
reproduce a problem without company data, use the sample Report.
