# Security

Please report suspected vulnerabilities privately. Do not open a public issue for them, and do not include credentials or customer data in a report.

On the [EtchBI repository](https://github.com/rafaelmocelin/etchbi), select **Security → Report a vulnerability** to send the maintainers a private report.

Operators should use a dedicated PostgreSQL role with only the SELECT privileges needed for the Dataset, protect the application's master key and backups, and restrict access to the service and its metadata database. See the [threat model](docs/threat-model.md) and [provider data flow](docs/provider-data-flow.md). No one outside the project has yet reviewed the SQL safety check or the credential storage. See the [account controls](README.md#accounts-and-permissions) for password requirements and temporary sign-in limits. See [account recovery](deploy/account-recovery.md) and the [optional HTTPS proxy](deploy/edge/README.md) for shared installations.
