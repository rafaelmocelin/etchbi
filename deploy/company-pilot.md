# Run a company pilot

Start with one team, one business question and synthetic data. Use separate
sign-ins for an Admin, a Member and a Viewer. Keep a fourth person outside
the pilot so someone can test a link without access. Agree on who may see
the source rows, conversations, exports and assistant responses.

## Decide where the work can happen

| Situation | Suitable starting point |
|---|---|
| An analyst already has an approved company tool in Claude Code | [Work in the existing session](claude-code-report.md). Keep data there if exports or additional tools are restricted. |
| One person may use an approved export offline | Open a [portable Report](claude-code-report.md#open-an-approved-snapshot-offline) locally. Anyone who receives a copy can read the included data. There is no central revocation. |
| A team needs ongoing access and refresh | Use a private EtchBI installation. Add a dedicated reader or an approved file. Start with a named recipient. |
| People already work in an approved assistant | After workspace setup, each person can [connect their own assistant](mcp-connector.md). Start with Read. Check client and workspace policies separately. |

Review company requirements before using real data. EtchBI currently has
local accounts, [optional authenticators and operator-assisted password recovery](account-recovery.md)
and three workspace roles. It lacks native SSO, mandatory MFA, SCIM,
group provisioning, inactivity timeouts and per-person row or column rules. See
[accounts and permissions](../README.md#accounts-and-permissions).
If different people may see different rows, prepare separately restricted
database views with dedicated credentials and separate Datasets. A Report
filter is a viewing choice. It provides no access restriction. If the
company requires controls you cannot supply, keep the pilot synthetic.

## Set up access

1. **Install privately.** Follow the [installation instructions](../README.md#install-from-a-checkout).
   Reserve a distinct hostname for each installation. Cookies can be
   [shared across ports](https://www.rfc-editor.org/rfc/rfc6265.html#section-8.5)
   on the same host. Keep the setup page private while creating the
   first Admin. Before team use, configure
   HTTPS, `ETCHBI_COOKIE_SECURE=true` and the public address, for example
   `ETCHBI_PUBLIC_APP_URL=https://reports.example.org`. Check that the
   first invitation and Report link show that exact address before
   distributing them. Revoke and replace links sent to an incorrect
   address. Keep secrets outside version control and protect the
   database and key volumes.
   A signed-out request to `/api/auth/session` must return 401. Check
   that no frontend or backend bootstrap identity is configured.
2. **Try the sample first.** Choose **Set up later** if a workspace model
   has not been approved. View the sample Report and change its period.
   Choose a workspace model before using the Configurator or asking
   questions in EtchBI. Review [provider data flow](../docs/provider-data-flow.md)
   for prompts, schema, samples, results, traces and external clients.
3. **Connect one source.** Follow the [reader and TLS instructions](data-sources.md#add-a-connection).
   Check **Update credentials** for each existing PostgreSQL connection.
   New connections default to **Require verified TLS**. An upgrade keeps
   the old choice. Confirm a trusted certificate and matching host, enable
   verification, test and save. Check a preview and a refresh.
   Choose a table or view. Verify what one row represents, the reporting
   date, units, exclusions and the exact numerator and denominator of
   any rate. Keep a small independent reference calculation. With a
   spreadsheet, check the sheet and column preview before importing.
4. **Invite each colleague.** Use **Workspace settings → Invite member**.
   Deliver each invitation privately to its intended recipient. Revoke
   unused invitations. In **Dataset settings → Access**, give a Member
   View and Chat only where needed. Give a Viewer View. Sign in separately
   and verify both the allowed Dataset and a Dataset they should not see.

Admins can see private work in their workspace. Members with View can
read ordinary Dataset conversations even when Chat is off. Authoring
conversations for Reports are limited to editors. Explain those audiences
before people enter sensitive questions.

## Publish the first Report

1. As the Member, ask a normal question, for example “How many tickets
   came in on Monday and Tuesday, and which queue had the highest
   escalation rate?” Check the period and compare with the source.
   Keep a useful Answer. Create a private Report, add a second view
   and reopen it to confirm both were saved.
2. Preview, publish and open **Share**. Publication alone does not
   grant a named recipient access to a private Report. Share with the
   intended Viewer. A workspace link has a broader audience. Any
   signed-in member of that workspace with the link can read the
   publication. Prefer a named grant when the audience is small.
   Create links only after publishing. A link
   issued before the first publication cannot open a draft. Publishing
   for the first time retires such links. If the team needs a workspace
   link, review the audience and create a new one. Links created for a
   publication continue to show the latest published version.
3. As the Viewer, check the published version, change the period and
   filter, then reset. Compare permitted CSV and PDF exports with the
   selection. Verify the draft and authoring controls stay out of view.
   Use a separate account to check the private link before and after
   its grant. Remove the grant and reopen the same direct address.
   If a person has lost Dataset access, look for **Grant paused** and
   choose **Remove grant** if it should stay off. Otherwise the grant
   will resume if Dataset access returns. Revoke each unwanted workspace
   link separately, even after choosing **Private**. Check both addresses
   in the recipient’s account. If Share cannot load, choose **Try again**
   before making any decision about the audience.
4. Edit the draft. Choose **Done** to leave editing. Use **View
   published report** to check what the Viewer sees. Republish when
   ready to share the edits. To rerun saved queries, choose **Refresh
   draft** for the working copy or **Refresh published** for readers.
   A file needs an approved replacement before its values can change.
   Compare a known total in both copies and check whether an older
   Reading still describes the current figures.

## Hand over administration

1. With the outgoing Admin still available, promote the successor in
   **Workspace settings**. Have them reload under their own account.
   Verify they can open the team Report, review its audience and inspect
   the audit log. Keep at least one active Admin.
2. Where credentials should change, have the database owner grant a
   new reader the minimum required access. In **Connections**, test
   the new login and save it on the existing connection. Have the new
   Admin verify the saved reader and preview the approved table. Retire
   the old login at the source and repeat the test. Confirm the source
   has the expected date and figures.
3. Review invitations, assistant permissions, links, scheduled work
   and recovery contacts. Remove the departing membership. Test the
   former session, a remaining reader and the successor independently.
   The author recorded on the Report stays the original author.
   Agree on who will respond to the next failed refresh.
4. As the successor, refresh a draft and compare it with the publication.
   Have the Viewer reopen the original link before and after **Refresh
   published**. Export the audit log and reconcile both role changes
   and each connection update with the people who made the changes.

## Run it and recover

| Routine | What to check |
|---|---|
| Before a meeting | Use **Refresh & history**. Confirm the published version, last successful time, period and one known figure. Daily scheduling uses UTC. Check the source's load time separately. |
| When a refresh fails | Expect the last successful data and a warning. In **Jobs**, find the affected Report. Check connection health, schema and reader grants. After correcting the cause, retry and compare the publication as the Viewer. A recovered source may still require [schema review](data-sources.md#when-a-published-report-stops-updating). |
| Access review | In **Workspace settings**, refresh the audit log and export the CSV. Reconcile invitations, roles, Dataset access, Report sharing, active links, assistant grants and exports. Secure the exported log. |
| Departure | Arrange continuing ownership with an Admin. Remove unnecessary shares and links, revoke the membership, and test a previously valid session and direct link. Rejoining needs fresh grants. Copies already downloaded or sent to an assistant remain with the recipient. |
| Backup and handover | Follow [backup and restore](backup-restore.md) and rehearse an isolated restore. Reconcile access changes since the backup. Check the recovered files and reader permissions before returning traffic. |

Rehearse password recovery with a synthetic user. Confirm that their older
sessions and assistant connections stop working, that their new password
works and that an enrolled authenticator is still required. Configure the
[HTTPS proxy](edge/README.md) or comparable limits before opening access.

**Sign out** ends that browser sign-in on the server. Other devices
and independent assistant grants have separate lifetimes. Other tabs
in the same browser recheck their session. Close sensitive screens on
shared devices because a suspended or disconnected tab can retain an
old display. Use **Connect
an assistant** to revoke a grant. A browser session
lasts at most 12 hours from sign-in by default. Set `ETCHBI_SESSION_HOURS`
to change it. Set the same policy and keys on all
instances. Check that proxy and infrastructure logs exclude credentials,
invitation and share URLs, and sensitive filter values.

## Decide whether to expand

Review the pilot with the people responsible for the data, access and
operations. Record who can approve access, who monitors failures and the
longest acceptable data loss and interruption. Test those recovery targets.
Review identity, database isolation, secure transport, key management,
log retention, provider agreements, network rules, backups, accessibility
and support with the appropriate owners. A rehearsal covers only the
tested installation. Establish a private incident reporting channel and
an escalation contact before exposing a service to a wider audience.

Use the [OWASP verification standard](https://owasp.org/www-project-application-security-verification-standard/)
to scope a separate security review. The [authorization](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html),
[logging](https://cheatsheetseries.owasp.org/cheatsheets/Logging_Cheat_Sheet.html)
and [session](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html)
guides give concrete review criteria.
