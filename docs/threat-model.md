# Threat model

EtchBI handles business questions, schema, credentials, uploaded files, query
results, Answers and Reports. An installation, its database operators, its
network and each configured model provider are separate trust boundaries.
Review [provider data flow](provider-data-flow.md) before connecting a source.

## Sources and SQL

Treat the model and all source text as untrusted. A model can write unsafe
SQL or give a misleading Answer. The mechanical checks cover execution.
Users should verify consequential Answers against the source and definitions.

Use a dedicated read-only account restricted to the approved relations. The
account's effective grants determine what a query can read. Selecting one table
in the Configurator does not narrow the account's other database grants.
Restrict network egress from the API and worker to approved endpoints. Only
trusted admins should be able to configure a database target.

[Adapter packages](../backend/query/adapters/packages.py) execute with the application's
privileges. Review the source and driver pins before building. Keep the installed
adapter directory read-only. Connections can choose only installed database IDs.

- **PostgreSQL.** EtchBI uses pglast for a single read, rejects writes and
  known unsafe functions, checks privileges at setup and runs queries inside
  read-only transactions. Schema access and table SELECT are required.
  PostgreSQL [documents the limits of read-only mode](https://www.postgresql.org/docs/16/sql-set-transaction.html).
  Restrict callable functions, views, extensions, schema privileges and
  inherited roles. Connection transport uses the PostgreSQL driver's defaults.
  Enforce the required network and TLS policy at the deployment boundary.
- **StarRocks.** SQLGlot parses the StarRocks dialect. This has a **weaker
  guarantee** than using the database's own parser. The server can interpret
  syntax differently. EtchBI rejects unsupported statement types, executable
  comments, hints and unrecognized functions. It disables multi-statement
  execution and local file transfers on the MySQL protocol connection.
  The driver checks [the reader's grants](https://docs.starrocks.io/docs/sql-reference/sql-statements/account-management/SHOW_GRANTS/)
  on each checkout. Give it direct SELECT on the approved tables or views.
  Additional roles and grants that cannot be verified are refused. Have the
  administrator check the [built-in public role](https://docs.starrocks.io/docs/administration/user_privs/authorization/built_in_roles/)
  independently. The individual account's grant listing cannot establish
  everything that role can do. Verified TLS is on by default. Turning it off
  removes server authentication and transport encryption.

Both readers limit a statement to 30 seconds and a result to 10,000 rows.
A single row can contain a large value and a small result can require a
large scan. Apply resource limits at the source. Review a database upgrade
against its parser, grant syntax and the native integration suite.

## Files and managed clients

A managed client controls its tools and export permissions. With no export
permission, keep all data and work inside that session. Never copy managed
credentials, tokens or MCP configuration into an export. A portable Report
contains the underlying exported rows, even when a filter hides them.
Distribute the trusted viewer separately from sensitive data. The viewer
runs locally without network requests or browser storage. It cannot prevent
copies, local backups, screen capture or access by browser extensions.

A workspace preview sends the file to the installation. The server uses a
bounded, short-lived parser for CSV, TSV, XLSX, PDF and portable Reports.
CPU, memory, size and time limits reduce resource risk. Run the parser under
the installation's restricted OS account and keep dependencies current.
Files provide data and display choices. They cannot supply executable SQL,
HTML or tool calls. Text in cells, extracted content and definitions can
still mislead a model if later included in a question or analysis.

Approval stores selected data in the install database under a dedicated
reader with access to one table. Check effective privileges, especially
grants to PUBLIC, before enabling imports. Include file data, the semantic
layer, cached results and exports in the installation's backup and retention
policy. Replacing the source cannot recall previous downloads or backups.
## Workspace and sharing

Disable bootstrap authentication in production. It grants broad access.
Secure accounts, TLS termination, logs, backups and the host. The credential
vault uses AES-GCM with keys derived per workspace. Keep the master key apart
from the database. Access to both can expose credentials, and encryption
at rest cannot protect a compromised running process. The install image
runs as a non-root user. The SQL checks and vault have had no external audit.

Until setup is complete, anyone who can reach the install can create the first
Admin. Keep it on a loopback or restricted address until then. New accounts
require at least 12 characters. Existing nonempty passwords remain valid.
[Account security](../deploy/account-recovery.md) supports optional authenticator
codes and password changes. The installation operator can issue a temporary
password code after verifying identity independently. There is no built-in
SSO or centrally enforced MFA policy. A time-based authenticator is susceptible
to phishing. Keep recovery codes separate from the device.

The database stores a digest of each high-entropy reset code. Redemption
requires a matching account and code within 15 minutes. It replaces the
password without creating a session or removing the second factor. Security
changes increment the account credential version, invalidate outstanding
reset codes and pending assistant approvals, and delete personal and OAuth
grants. Old browser cookies are refused on their next protected request.
This cannot stop an already authorized operation or recall downloaded data.
The master key also protects enrolled authenticator secrets. Losing it can
lock users out. Follow the [restore procedure](../deploy/backup-restore.md).

Password sign-in and existing-account invitations share a temporary
limit per normalized email across workspaces. Five failed checks within
a minute pause verification until the oldest of those failures is a
minute old. A successful check clears the counter. A correct password
without a workspace membership grants no session and leaves the user
free to accept a new invitation. During the pause the API returns HTTP 429
and a `Retry-After` delay in seconds. Previously signed-in sessions
continue to work. Someone who knows an address can temporarily delay
that person's sign-in. Limit traffic at the network edge as well,
especially for requests spread across many addresses. The [optional HTTPS
proxy](../deploy/edge/README.md) covers credential traffic across accounts.

An additional rolling 24-hour limit stops six-digit checks after 12
failures against an enrolled authenticator. This budget uses a separate
keyed digest of the user ID. Successful sign-ins do not clear it. An
unused backup code still works subject to the short limit. With a password
and an unused backup code the user can replace the whole set, ending
old sessions and assistant grants without receiving a new session.
The last code is reserved for replacement or signed-in removal.

The metadata database stores up to five failure times under a keyed
digest of the normalized email, including for unknown accounts. All API
processes must use the same session secret. Changing that secret resets
the effective counters and invalidates session cookies. Expired counters
stop affecting sign-in immediately. Later failures remove expired rows
in batches, so a quiet installation can retain old rows.

Each API process admits up to eight simultaneous password sign-ins and
invitation submissions combined. Further requests wait before opening
a database connection. Allow for every process, the worker and other
traffic when sizing PostgreSQL. This cap does not limit the number of
requests waiting at the HTTP layer.

The repository's root Compose file is a development stack. It accepts a
built-in identity, uses published default keys and publishes database ports.
Do not use it for real data or expose it to a network.

A private Report limits the Report and its working views. Dataset access
still allows independent analysis of the underlying rows. Named viewers of
a private Report need Dataset access and can see the published version.
A named grant pauses while Dataset access is off. Retire the paused
grant to prevent it from resuming. A live workspace link can show
the publication to a signed-in member of that workspace without a
Dataset grant. Review and revoke links separately, including after a
change to Private. Revocation affects future access and cannot recall
data already read.

The remote MCP endpoint serves eligible workspace content under a personal
token. It checks membership and current grants on reads. The authorized
client receives the tool results. Store the token only in that client and
revoke it when access should end. EtchBI checks browser access to links
separately.
