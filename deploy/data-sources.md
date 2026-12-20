# Choose a data source

Start with the smallest amount of data your task needs. Confirm where the
data may be processed and stored. Access to a tool in one application does
not give another application permission or credentials to use it.

| What you have | Where to work | How the numbers change |
|---|---|---|
| A read tool in managed Claude Code, uncertain export permissions | [Analyze inside the approved session](claude-code-report.md#stay-in-the-approved-session) | Ask for another read in the session. |
| An approved aggregate export, no workspace admin rights | [Open a portable Report](claude-code-report.md#open-an-approved-snapshot-offline) | Open the next approved snapshot locally. |
| A file approved for an EtchBI installation | [Import a file](#import-a-file) as a workspace admin | Replace the selected rows when the source changes. |
| Direct read-only database credentials | [Add a Connection](#add-a-connection) as a workspace admin | Queries and refreshes read the live source. |

Try **Daily KPIs → Reports → Sample performance report** on a fresh install
to explore filters without an external source or model key.

## Import a file

1. Open **Datasets → New dataset → Import a file**. Choosing a file uploads it
   to the installation for preview. Approve the **whole upload** first, including
   any other sheets or pages. Only the selected data is saved on confirmation.
2. Choose a worksheet, detected PDF table or page text where applicable.
   Check the row count, column names, types, dates, units and example values.
   Correct the source and choose it again if extraction changed its meaning.
3. Name the Dataset. With ordinary files, choose **Dataset only** for editable
   definitions, or choose a Report calculation. For example, for one row per
   order, choose **Report · Sum**, measure `revenue` and group by `site`.
   **Report · Count rows** counts rows, including rows with missing measures.
   For a conversion rate choose **Report · Rate**, numerator `orders`,
   denominator `visits` and optionally group by `site`. Each filter recalculates
   the percentage from the column totals. Each sum skips missing values
   independently. A missing total or zero denominator leaves no rate.
   A portable Report already supplies its views and definitions.
4. Choose **Create dataset** or **Create private report**. Both paths work
   without a model. Verify the totals against the original file. For a single
   unambiguous date field, review the Period control. A private Report starts
   as a draft.

**Model-assisted setup** starts the Configurator. Use it only with a provider
approved to receive schema details, examples and your replies. Later chat
can also send query results, including text extracted from documents. See
[provider data flow](../docs/provider-data-flow.md). Saved SQL refresh and
ordinary Report filters work without sending a model request.

### Formats and limits

| Input | Prepare it this way |
|---|---|
| CSV or TSV | Use UTF-8, one header row and a consistent field count. Empty fields are missing. Use ISO dates such as `2026-08-31` and check inferred types. |
| XLSX | Choose one visible worksheet with a header. Recalculate and save before uploading. EtchBI uses saved formula results and leaves absent results blank. Up to 64 visible worksheets and 40 MiB expanded. |
| Digital PDF | Up to 50 pages. Choose a detected table or **page text** with page numbers. Complex layouts may need a CSV export. Scans require approved text extraction elsewhere. |
| Version 1 `.etchbi.json` | Use the [format and example](etchbi-report/SKILL.md#approved-snapshot). Keep IDs with leading zeros as strings. Include 1 to 12 views over one table. |

A file may contain up to 10 MiB, 50,000 data rows, 128 columns, 500,000
cells and 32 KiB per cell. The selected table also has a 10 MiB text budget.
Complex or encrypted documents can fail earlier. Export a smaller selection
or a value-only CSV when this happens.

A workspace detail view previews at most 200 matching rows in file order,
20,000 cells and 1 MB. The aggregate still uses all matching rows. An
aggregate view must fit within 1,000 result rows, 20,000 cells and 1 MB.
Reduce the number of groups if it exceeds these limits.

### Replace or remove a file

- Open **Dataset settings → Replace file**. For another workbook, EtchBI looks
  for the previous worksheet by name. For another PDF it looks for the same
  page and table number or the page text option. If that choice is missing,
  choose one explicitly. Check the preview, especially if the layout changed,
  then choose **Replace rows**. Keep the original headings, order, types and
  business meaning. Use a new Dataset for a new layout or new definitions.
  Older imports may ask for the exact original file and selection once to
  verify the headings. If unavailable, create a new Dataset.
- Replacement preserves access, edited definitions and saved queries. A new
  portable file replaces the rows, leaving existing Report designs in place.
  Check the refresh status, dates, labels and readings before publishing.
  A previously published version keeps its own refresh schedule. Readers
  may still see the previous total even when a new filter reads the updated
  rows. To update those totals now, open the Report as an editor and choose
  **Refresh published**. Check the published result. If you also want readers
  to see a changed default period or layout, review the draft and choose
  **Republish**. Refreshing never reopens a file on your computer.
- **Remove dataset** permanently deletes the imported rows and definitions
  from the installation. Saved or recoverable work blocks removal. Check the
  dependency message and retention period before proceeding. Copies, exports
  and backups have their own retention rules.

## Add a Connection

1. In **Connections → Add connection**, choose the engine. Use the database
   host reachable from the EtchBI server. Inside Docker, `localhost` points to
   the container itself.
2. Enter the host, port, database and dedicated reader credentials. Use the
   grant examples in the form with the database administrator.
   Keep certificate verification on for a network database. Use the
   hostname on the certificate. The API and worker must both trust the
   issuing authority. Arrange private CA trust with whoever manages the
   installation. A browser certificate alone covers a different connection.
   - **PostgreSQL** defaults to port 5432. Grant schema `USAGE` and table or
     view `SELECT`. Remove write privileges, including column-level grants.
     New connections require a [trusted certificate and matching host](https://www.postgresql.org/docs/current/libpq-ssl.html)
     by default. Pasting a new connection string resets the checkbox.
     Select the TLS policy in the form. URL parameters such as `sslmode`
     and local certificate paths are not imported. For an existing
     connection, check **Update credentials**, enter the password and
     test the saved setting. An older connection with verification off
     keeps the [driver default](https://magicstack.github.io/asyncpg/current/api/index.html#asyncpg.connect),
     which can allow an unencrypted session.
   - **StarRocks** uses the frontend MySQL protocol port, usually 9030.
     **Verify certificate** checks the hostname and issuing authority. For a
     private CA, paste its public PEM certificate or bundle (up to 64 KiB).
     **Encrypted (private network)** requires TLS without verifying server
     identity. Use it only on a trusted private network or VPN.
     **None (unencrypted)** sends traffic in clear text.
     Grant `SELECT` directly or through active read-only roles. EtchBI
     inspects every assigned role, including inherited and inactive roles,
     with `SHOW GRANTS FOR ROLE` (up to 64 roles and five levels). It rejects
     write privileges and grants it cannot verify. The cluster administrator
     must keep the built-in `public` role read-only.
3. Choose **Test connection**, save the tested settings, then choose **New
   dataset** and a readable table or view. The Configurator uses the workspace
   model to ask about grain, metric definitions, units and dates. Review these
   before relying on Answers. If a table disappears, check the selected
   database and grants, then test again to reload the table list.

You can inspect tables and sample rows before choosing a model. If setup is
missing, follow **Set up a model in Workspace settings** and then select the
table again. For a saved Dataset, open **Continue configuration** from
**Datasets**. An installation administrator can set
`ETCHBI_MODEL_PROVIDER_LOCKED=true` to use the installation provider for
every workspace. In that case, ask that administrator to configure the model.
See [provider settings](.env.example).

## Make a Report you can reuse

In a Dataset with a date column and a configured model, try a request like this.

> Build a Report for August 2026. Let the Period control set the dates.
> For each period, rank operators by signups. Show the top three operators'
> combined share of all signups in one number card and their individual
> counts in a bar chart. Exclude manual rows from both calculations.
> Use the chart note for that exclusion and the Reading for what changed.

Select a different month and check the values, then choose **Use the report’s
period** to reset. A dated Answer can contain fixed dates even after you save
it. If a view says **Not filtered by period**, ask the editor to make it follow
the Period control. Refreshing the same query keeps its fixed dates.

**Note stays fixed** marks text that stays with the chart when the numbers
change. Open the view’s info button to see which dates and filters its
Reading describes. **Update reading** asks the workspace model for new text.
Changing the dates or filters alone makes no model call.

Choose **Export** for a view’s CSV or the published Report PDF. For views
that follow the Period control, the CSV filename gives the first and last
day and, when applicable, the comparison dates after `vs`. Use those dates
when reading the file. A SQL column such as `august_ftds` keeps its original
name as the Period changes so spreadsheet references continue to work.

## When a published Report stops updating

Open **Refresh & history** from the Report conversation. **Refresh
published** reruns the saved publication. **Refresh draft** updates the
editable version. To change the layout for readers, edit and republish.
For a published Report you can also select **Refresh: daily**. The worker
checks on each UTC day and skips a publication already refreshed that
day. An on-open check can also refresh stale data. Neither setting
guarantees that a warehouse load has finished.

1. Check the last successful time. If the source is unavailable, readers
   can still see the previous results with a warning. Verify the Connection,
   privileges and the saved query's columns before treating them as current.
2. If a column changed, have an Admin open **Dataset settings → Schema →
   Check for changes**. Compare the added, removed and modified columns
   with the intended schema. Check with the database owner before accepting
   an unexpected removal. Rechecking alone preserves an outstanding warning.
3. Restore the source or update the affected definitions and saved work.
   After a reversal the schema can still need review. **Accept current
   schema** confirms the structure. Follow **Continue configuration** if
   offered and verify the Dataset is ready.
4. An Admin can retry a failed background refresh from **Jobs**. An editor
   can refresh the publication directly. Reopen it as a reader and compare
   the period, labels and a known total against the source. A successful
   query and a completed schema review are separate outcomes.

## Who can see the result

Review the Dataset grants and Report audience separately. Members with chat
access may ask about the underlying Dataset independently of a Report.
Private drafts remain available to their creator with edit rights and to
admins. Publish before sharing with viewers. A named viewer of a private
Report needs Dataset access and sees its published version. Treat a
downloaded copy as a separate disclosure. Revoking access cannot recall it.

Operators should secure the [installation and backups](../README.md#data-and-backups).
The private installation database needs permission to create schemas and
reader roles. File recovery needs the data, grants, roles and matching
encryption key. A metadata-only export omits required parts of that recovery.
