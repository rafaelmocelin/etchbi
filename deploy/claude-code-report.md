# Use EtchBI with managed Claude Code

You can keep the existing Bedrock session and the read tool your organization
already provides. There are three independent ways to work. Choose the first
one that fits the permissions you have. You never need to copy a login,
a token, or a managed MCP configuration into EtchBI.

## Stay in the approved session

When export permissions are uncertain, paste the following into the managed
session and add your question. This works without opening EtchBI, installing a
skill or adding a server. It produces an analysis and semantic model in chat.

```text
Use only the authorized read-only tools already in this session. Keep the
analysis here. Do not export data, write files or change any configuration.
Before querying, read matching notes in etchbi-report/semantic/ if available.
For my question below, identify the approved source, grain, time zone, date
coverage, dimensions and metric definitions. Check the totals and freshness
using small aggregate reads. Show the key figures, trend, breakdown and
limitations. Give me a reusable semantic model with the definitions, units,
filters, keys and null handling. Ask for any missing scope that changes the
answer. If the data is unavailable, tell me what is missing.
```

## Build a snapshot with the kit

1. Check the [semantic folder](etchbi-report/semantic/README.md) for the approved
   table or view. Confirm the grain, time zone, exclusions and metric formulas.
2. Query only with existing authorized read-only tools such as the StarRocks MCP.
   Keep results in the managed session by default. Never add servers or change permissions.
3. Only after explicit user approval and policy authorization for the export and
   location, save complete aggregate rows directly to local CSV or JSON. Use the
   [quickstart](etchbi-report/README.md) to write the spec. Review all definitions.
   Exclude credentials, SQL, personal data and HTML from every file.
   From the extracted `etchbi-report/` directory with approved paths, run

   ```sh
   python3 build_report.py --input rows.csv --spec spec.json --semantic semantic/team.semantic.json --output report.etchbi.json
   ```

If local Python is prohibited, use the approved prompt below for a small complete
download or permitted copy. Keep the work in chat if accuracy or approval is uncertain.

## Open an approved snapshot offline

For one download, use `/etchbi-offline.zip` on your trusted installation.
Extract the kit, open `etchbi-report.html` and try `example.etchbi.json`.
It includes this guide and the optional skill. To build a kit from a
checkout, run `pnpm --dir frontend install --frozen-lockfile`, then
`make offline-report`. The files are in `frontend/dist/`.

1. For the viewer alone, choose **Download offline viewer** on the **Datasets** page, or open
   `/etchbi-report.html` on your trusted EtchBI installation. For example, if
   EtchBI is at `https://etchbi.example.org`, use
   `https://etchbi.example.org/etchbi-report.html`. That file needs no EtchBI
   login or admin rights. Your network may still require sign-in. If it
   opens in your browser, save the HTML file and reopen the local copy.
   Choose **Try example** while disconnected before handling organizational data.
2. If exporting the requested aggregates is permitted, choose **Approved export**
   under **Report prompts**, copy the prompt into Claude Code and add your question,
   period, source and approved destination. Keep the output small. Some installed
   MCP tools truncate results or save files only on their server.
3. Choose the resulting `.etchbi.json` file, drop it into the viewer, or paste JSON
   if approved. In a chat, use **Download** or **Copy code** to keep the
   JSON punctuation intact. If quotes change, request the original file.
   Replacing every quotation mark could change names or other data.
   Check the date, row count, grain, totals and definitions before
   using a finding. A filter recalculates the figures from the selected rows.
   Readings and summaries describe the original snapshot.
4. To update the snapshot, repeat the approved read and open the new file.
   **Close report** removes the active snapshot from the viewer. Follow your
   organization's storage and clipboard rules. The JSON contains its rows.

A portable Report is a local snapshot. The HTML runs in a browser without
network or browser storage. A workspace import sends the file to that
installation and requires separate approval. An installed workspace can also
use an approved CSV export. An MCP in Claude Code does not grant another app
direct access to the source. EtchBI's own MCP serves existing workspace content
in the other direction.

For an optional reusable command, if your policy allows skills, place the entire
[skill folder](etchbi-report/README.md) at `~/.claude/skills/etchbi-report/` or an
approved project's `.claude/skills/etchbi-report/`. Use `/etchbi-report` followed by the
question and scope. Managed policy may limit
[skills](https://code.claude.com/docs/en/skills) or
[MCP tools](https://code.claude.com/docs/en/mcp).
[Bedrock](https://code.claude.com/docs/en/amazon-bedrock) remains the model
provider configured by your organization.

## Use a live connection when available

With separate approved database credentials, a workspace admin can connect
PostgreSQL or StarRocks, choose a relation and configure a Dataset. Use this
route for refresh against the live database. EtchBI has its own model settings
and data handling. Check the destination before using workplace data.

## File format and example

[The skill](etchbi-report/SKILL.md#approved-snapshot) contains the full file
format and a minimal example. [The example Report](../shared/portable-report/example.etchbi.json)
uses fictional sites. Line groups sort by x, bars by descending aggregate and
then x, and tables retain input order. Counts include all matching rows.
The other aggregates ignore null measures. For a weighted rate include both
components, use `aggregate: "ratio"`, set `y` to the numerator column and
`denominator` to the other column. Both totals recalculate on each selection.
Try **Cedar** in the example. Click-through rate changes from 2.8% overall
to 3.13% for that site. Currency is USD.

Developers can run `pnpm --dir frontend build:portable` to generate
`frontend/dist/etchbi-report.html`. The regular production build includes it.
Run `pnpm --dir frontend test:portable` with Playwright Chromium or set
`ETCHBI_BROWSER_CHANNEL=chrome` to use installed Chrome.
The single HTML file includes its fonts and scripts. Never substitute an
HTML file produced by a data source for the trusted EtchBI viewer.
