# Build an offline EtchBI Report

Extract the kit and open `etchbi-report.html` in a browser. Try the fictional
`example.etchbi.json` first. The local builder needs Python 3.9+ and uses no
network or third-party packages.

1. In managed Claude Code on Bedrock, check [semantic](semantic/README.md) for
   your table's definitions. If skills are permitted, use [the skill](SKILL.md)
   with `/etchbi-report`. Otherwise describe the question, period and source in chat.
2. Use the existing authorized read-only StarRocks MCP. Confirm totals and
   coverage. Keep results in the session by default. Never change permissions
   or add servers.
3. Only with explicit user approval and policy permission for local export,
   save complete approved aggregate rows directly from the tool. Omit personal
   data, credentials, SQL and HTML. Review every semantic term before export.
   If Python is prohibited, follow the small-file fallback in [the skill](SKILL.md#approved-snapshot).

For a fictional trial, save this as `rows.csv` in a local working directory.

```csv
day,site,impressions,clicks,organic_sessions
2026-11-16,Cedar,18000,540,453
2026-11-16,Harbor,13409,354,320
```

Save this as `spec.json`. Optional fields include `summary` and `definitions`.
Omitting `as_of` uses today's UTC date.

```json
{
  "title": "Search sample", "as_of": "2026-11-30",
  "source": "Fictional", "grain": "One row per site per day",
  "views": [
    {"title": "Clicks by site", "type": "bar", "x": "site", "y": "clicks"},
    {"title": "Click-through rate", "type": "number", "aggregate": "ratio",
     "y": "clicks", "denominator": "impressions", "format": "percent"}
  ]
}
```

Run from the extracted `etchbi-report` folder, adjusting paths as needed.

```sh
python3 build_report.py --input rows.csv --spec spec.json --semantic semantic/example.semantic.json --output report.etchbi.json
python3 build_report.py --validate report.etchbi.json
```

Drop the result into the viewer and check the 894 clicks. Filters recompute
the rate from totals. Follow local retention rules for all files. Workspace
import needs separate approval.

Use CSV, TSV, JSON (array of objects or `columns` and `rows` arrays), or JSONL
(one object per line). Override the extension with `--format`, required for
`--input -`. CSV and TSV empty fields and literal null become missing values.
Prefer JSON strings for IDs. Header changes print to stderr. Use the resulting
names in views and field definitions, or require exact names with
`--no-normalize-headers`. Omit `--semantic` when no approved file applies.
