# EtchBI architecture

This describes the running system. Terms are defined in [CONTEXT.md](../CONTEXT.md).

## The rule

**The model writes the Answer. EtchBI formats, saves and shares it.**

EtchBI never reshapes, rewrites or discards what the model submitted. It blocks only what is
mechanically wrong ([Mechanical checks](#mechanical-checks)), and it reports those back to the
model as ordinary tool errors. Judgments about quality live in the evaluation harness, never in
the product.

## Goals

These are design targets. They are not measured results or a promise of accuracy. The
[README](../README.md#measured-timing) reports dated timing, including a missed target.

- Answers and reports at least as accurate as giving the default model (GPT-6.1 Sol, low effort) the Dataset
  directly, on every benchmark case.
- Every headline number has context: reports always carry the selected period and the previous
  period.
- Anything shown can be kept, put in a report, filtered by period and population, shared, and
  refreshed without calling the model.

## Platform

Connections, the credential vault, read-only SQL checks, the `CustomerPool`,
the Configurator and semantic layer, Datasets and
access control, auth and workspaces, the Opper runtime (`agents/opper_client.py`,
`agents/openai_compat_client.py`), `llm_calls` observability and the context manifest, the job
queue and worker, dashboard sharing and share links, dashboard operations (timeline and undo),
free-placement layout, and the design system.

## Data sources

A Connection selects one [registered database adapter](../backend/query/adapters/registry.py).
Each [adapter package](../backend/query/adapters/packages.py) supplies its SQL and driver
operations, public setup fields and any extra driver dependencies.
The API and worker share the same selection for setup, query execution,
refresh and saved reads. A Dataset describes one table or view. Expose an
approved join as a view when several tables define the business grain.

The PostgreSQL and StarRocks adapters provide native discovery, grants,
statistics, SQL, error hints and fixed role examples. `CustomerPool` keys
leases by workspace and Connection and checks the current credentials each
time. StarRocks also selects the trusted Dataset database on the leased
socket. Queries have a 30-second statement limit and a 10,000-row result
budget. The native readers request at most one extra row to detect overflow.
The data owner controls access through the source role.

[Approved file snapshots](../backend/imports/) enter a
separate, bounded parser. Preview and approval independently parse the same
selection. Approval creates one PostgreSQL table and restricted reader in
the install database, a Dataset and semantic definitions. A portable Report
also creates private views using SQL generated from its data-only choices.
These operations run without a model. Replacing a compatible snapshot
invalidates prior working results before the refresh jobs run. Uploaded
definitions never silently replace edited definitions.

The standalone viewer opens local JSON in the browser. It has no database
connection or model client. An existing MCP tool in a managed Claude Code
session can supply an approved export.

## Connected assistants

`backend/mcp_server/` exposes Streamable HTTP at `/mcp`. A host supplies
the model and handles the conversation. An individual Bearer credential
maps to a workspace membership. [Optional assistant sign-in](../deploy/mcp-connector.md#operator-setup)
for ChatGPT or Claude issues expiring Read credentials. Authorization uses the live role and
Dataset grants as well as the [chosen access](../deploy/mcp-connector.md#adding-the-connector-as-a-member).
The four Read tools expose permitted Datasets and saved work. Analyze adds
field discovery and bounded aggregate queries. Draft adds a private Report
created under the author's identity. Repeated identical requests can return
the existing draft. Read and write paths recheck access. No workspace model
or client-supplied SQL is involved.

The installed UI includes a self-contained MCP Apps file. When present,
`fetch_report` advertises it at a content-versioned URI. Compatible hosts
pass the structured result to the embedded card. It can inspect returned
rows and ask the host to open a publication link. There are no credentials
or additional calls in the component. Text and links work without the card.
Revoking access stops new reads. A previously returned snapshot may remain
in a host's history.

## Chat answer

```
user message
  └─ context: instructions + Dataset knowledge capsule + Lasting preferences
              + Conversation history (+ the Report's views, when the conversation is about one)
  └─ model loop, tools: run_sql, submit_answer, record_memory (and the report tools)
        run_sql(sql, purpose, formats?)  → safety harness → CustomerPool → rows (capped sample)
        submit_answer(markdown, visuals?, follow_ups?)
              visual = { id, title?, sql, chart? }   → EtchBI runs each query, draws it, saves the turn
  └─ SSE: thinking_trace_entry / query_started / query_completed while working,
          then the whole text and its visuals, follow_ups, done
```

- **`run_sql`** returns the rows (a capped sample of 200, plus row count and a `truncated` flag),
  like the direct-model setup. When the result lists groups (a plain `GROUP BY`), it also
  carries `totals_of_all_rows`: the total of every `SUM` and `COUNT` column over all rows, not
  only the rows shown, so the model quotes a total instead of adding rows in its head. Which
  columns add up is decided from the SQL (`query/additive_columns.py`); averages, distinct
  counts, ratios, window functions and queries with `ROLLUP`, `CUBE`, `GROUPING SETS` or a
  `UNION` get none. The same totals line follows the rows in the history and in Update reading.
  No evidence envelope, no findings.
- **`formats`** is the model's declaration of what the columns it will quote are (`percent`,
  `change`, `points`, `currency`, `count`, `number`). EtchBI returns a `"<column> (display)"`
  string next to each declared value, in the rows and in `totals_of_all_rows`, written by
  `query/display_values.py` (half-up rounding), and the model quotes it instead of converting a
  fraction itself. A column with no declared format has no display string. The formats are kept
  on the run, so the history shows the same strings in later turns. An unknown format name is
  a tool error and the query is not run.
- **`(share of total)`**: when a result has `totals_of_all_rows` and its SQL lists every group
  (`covers_every_group`: no `LIMIT`, `OFFSET`, `FETCH` or `HAVING` on the outermost select),
  each row carries `"<column> (share of total)": "16.9%"` right after each additive column
  (after its `(display)` string when it has one), computed by `query/display_values.py`
  (`with_shares`, one decimal, half up). A column qualifies when its total is positive and none of
  its values is negative or not a number; NULL gets no share. The qualifying columns are decided
  over all rows when the query runs and kept on the run (`share_columns`), so the history prints
  the same strings. After a `LIMIT` or `HAVING` there are no shares; the model computes
  `x::numeric / SUM(x) OVER ()` in SQL and declares it `percent`, and that column's sum over the
  returned rows is in `totals_of_returned_rows_only` (`share_ratio_columns`): the top N's
  combined share, so the model does not add it up.
- **Errors sent back to the model** (a rejected submit, report or edit, a bad `formats`, slots
  in `run_sql`, the query budget, an unknown tool) are kept in the turn's `thinking_trace` as
  `{"tool_error": {tool, error, input}}` with the call's arguments cut to 8 KB. The chat timeline
  skips them; View trace lists them.
- **`submit_answer`** carries the markdown and its visuals. `[[visual:<id>]]` on its own line
  places a visual. The one with id `answer` is the answer visual, required when the Answer has
  data. EtchBI runs each visual's query, reusing an identical query already run in the turn, and
  draws the chart from the full result. A mechanical problem goes back to the model as a tool
  error. Nothing judges the text.
- **The text arrives whole** with the submit call. While the model works, the trace shows each
  query and its row count.
- **HTTP disconnect does not own Answer execution.** The chat route persists an assistant turn
  in `streaming` state, retains its controller independently of the SSE subscriber, and updates
  that same turn with the original Answer or an incomplete outcome. Conversation reads expose
  the pending turn for bounded client reconciliation. The controller is process-local; durable
  execution across process loss requires a separate job/lease design.
- **The loop has a call budget** (12 queries, 18 with reasoning; 24 model calls). On exhaustion or a provider
  failure the turn ends with a plain failure message and the work so far stays in the trace. A
  turn never completes with empty answer text.
- **`record_memory`** saves a Lasting preference when the user asks EtchBI to remember
  something.

### Chart suggestion

```json
{ "type": "number" | "line" | "bar" | "table",
  "x": "column", "y": ["column", ...], "series": "column?", "compare": "column?" }
```

The request can also name a detail column, labels, number formats, a comparison label and a note.

- EtchBI draws it from the **full** result ([widgets](../backend/widgets/from_result.py)).
  `compare` on a number gives the delta against the named column (for example, the previous
  period's value).
- A chart that names a column the result lacks goes back to the model as a tool error.
- With no chart request EtchBI picks from the result's shape: one row → number, a date column
  plus numbers → line, one category plus numbers → bar, anything else → table.
- Every number on a chart comes from result rows. The model supplies titles, labels and notes,
  never chart values.

## Mechanical checks

These are the only checks in the product. Each is a fact about the SQL or the tool call, and each
goes back to the model as an ordinary tool error so it can fix it. None reads the model's text for
meaning.

1. **Unsafe SQL** includes writes and multiple statements. The native parser is pglast for PostgreSQL and SQLGlot for StarRocks.
2. **A query that fails:** `run_sql` or the query of a visual or view errors, or the
   query fails once its period slots are filled.
3. **A missing submit:** the model ends its turn without `submit_answer` (or `submit_report` /
   `edit_report`); it is reminded once, and the turn then fails with a plain message.
4. **Typed values:** a visual's or view's query does not read the Dataset table, so its chart would
   show values typed into the SQL that never refresh.
5. **An unknown slot:** a slot name other than the four period slots, or a slot used in `run_sql`.
6. **An empty visual or view:** its query returns no rows.
7. **The FILTER sum and the FILTER ratio:** a sum that adds FILTERed and unfiltered aggregates, or a
   ratio of an unfiltered aggregate over a FILTERed one. Both read rows the FILTER was meant to
   exclude.
8. **Text from unread results:** text submitted with a query whose result the model has not read.
   EtchBI runs it, returns the rows, and the model writes the text again from them. This checks that
   the text could have been written from the rows, never what it says.

A visual that is never placed, a placement with no visual, a chart naming a missing column or
a submit missing a required field also goes back to the model.

A budget error ends exploration (query cap) and a provider failure ends the turn; neither judges the
Answer.

## Reports

A Report is a Dashboard. It is built and changed in the same conversation, by the same model
session, with the same context.

```
"build a report on ..."
  └─ model explores with run_sql, then submit_report(views[], filters[]?)
        view = { title, sql (with period slots), reading, chart? }
  └─ EtchBI: fills the slots for the default period, runs each view, draws charts,
            publishes the Report in one transaction, records a Dashboard operation

"make view 2 weekly" / "add that to the report" / "drop the revenue view"
  └─ model: edit_report(changes[])
        change = add {view} | update {view_id, view} | remove {view_id}
  └─ EtchBI applies only the named views; layout and user-renamed titles stay;
            one Dashboard operation per edit, so undo and the timeline work

"show it for July"
  └─ model: edit_report(period)
  └─ EtchBI runs every view that follows the period for July; if the model has not read
            those rows they go back to it and nothing changes; the message it then writes
            is accepted and the period applied
```

- **A view states the rows it counts:** the conditions in its own `WHERE` (or its
  grouped CTE's), period conditions left out, written alike when they mean the same
  (`query/population.py`). Report views carry them (`population`, `population_differs`) in the
  hydrated and published layout; the tile shows "Rows: …" under the Reading, and "Counts
  different rows from the other views" when a view differs. The build or edit receipt names
  such a view. Nothing of this goes to the model.
- **Typed period dates** in a view without slots that equal the report's own period are a
  mechanical error in `submit_report` and `edit_report` (`typed_period_dates`).

- The [Answer instructions](../backend/skills/answer/v6.md) distinguish a combined
  measure from a comparison of its parts. A chart note is static. For a combined
  share the model is asked to put the share in the number card's query so it
  can refresh with the selected population.
- **A Report requested in chat** uses the conversation history. The
  instructions ask the model to carry the earlier
  finding into one view by default and include supporting visuals on request. The model
  authors the views. EtchBI preserves its submission.
- **Add to report** sends the selected source queries explicitly. The model adapts each to
  the period slots where applicable, runs it and writes its Reading from those rows.
  The [complete Answer action](#complete-answer-saving) includes every placed
  visual in order.
- **Mechanical changes** (drag, resize, rename, add a filter from the Control bar) are direct UI
  actions with no model call.
- **New views go to the end** of the layout; the user's placement is never re-packed.

### Period control and slots

Every Report on a Dataset with a main date column (from the semantic layer) has a Period control.

- **Default period:** what the user asked for. A named period ("August 2026") is stored as a fixed
  range; relative wording ("last month", "latest") is stored as a relative preset anchored to the
  latest data date (the existing `latest_data_date` mechanism).
- **Slots:** EtchBI computes four dates and fills them into the view SQL before validation:
  - `{{period_start}}`, `{{period_end}}`: the selected period, **half-open** (`period_end` is the
    first day after the period);
  - `{{previous_start}}`, `{{previous_end}}`: the equal-length period immediately before it.
- **Substitution** replaces each slot with a typed date literal EtchBI generated
  (`DATE '2026-08-01'`), then runs the safety harness on the result. The values never come from
  user text.
- A view whose SQL has no slots is **not filtered by period** and says so on the view.
- An unknown slot name, or SQL that fails after filling, goes back to the model as a tool error.

### Population filters

- **Who adds them:** anyone, at any time, from the Control bar, choosing a Filter candidate (the
  semantic layer plus profiler cardinality, as today). The model may also include filters in
  `submit_report` when the request implies them.
- **Application.** The selected adapter places predicates on reads of the Dataset before aggregation. It follows direct column projections through CTEs and derived tables. Computed projections can lose that lineage.
- **No stripping:** if a view's own SQL already constrains that column, EtchBI leaves the SQL
  alone and the view shows that it is not affected by that filter. EtchBI never removes or
  rewrites a condition the model wrote.

### Readings

- A Reading is kept exactly as written. Its label records the time, period, filters and
  applicable breakdown. New Readings also carry a versioned digest of the ordered result
  rows. Object key order is immaterial. Changing a ranking, value or row count changes
  the digest. Refresh preserves the original label.
- The server compares the displayed rows with that label during hydration and live reads.
  Readers get a status in place of the digest. A different selection takes precedence
  over the notice for changed data. For an older Reading, a later refresh alone warrants
  a note about uncertainty. Imported file Readings follow their source revision.
- An editor can choose **Update reading** to send the view's SQL and current rows to the
  model. After a view-menu refresh, the server repeats the authorized query for that
  selection instead of falling back to the draft's retained result. On query failure
  it skips the model call. Saving the Reading records its result digest and keeps
  the title. The draft cache and publication are independent. The editor checks
  the new Reading against the result when the view loads again.
  Opening, refreshing and comparing results are independent of the model.

## Saved items

- **Kept Answer (Pin):** an Answer exactly as written (SQL, Reading, chart suggestion), refreshed
  with its fixed SQL and no model call. Its version changes when its SQL changes.
- **Report view:** stored as a pin on the Dashboard, with its slot SQL, Reading, Reading label and
  chart suggestion.
- **Report:** a Dashboard with its views, layout, Period control default and filters. Publishing
  is one transaction. Refresh and viewing fill slots, inject filters,
  re-run SQL and redraw charts. No model call.
- **Selected-view refresh:** ordinary tile reads may use the saved default cache. An explicit
  canvas Refresh opts into a fresh read of the selected period and filters; it does not mutate
  the Pin or published-result caches. Published readers still execute the frozen published SQL.
  The canvas retains its last successful data and Reading provenance separately from a failed
  request, labels the actual displayed selection, and guards responses by Report, selection and
  per-tile request identity. A missing comparison baseline can fall back to the current series
  with an explanation. Persisted Pin and publication refreshes retain their existing paths.
- **Connection failures:** known driver connection-loss and socket errors are distinct from SQL
  rejection in query telemetry and tool/trace messages. Their customer-facing message explains
  unavailability without exposing connection details or suggesting identifier repairs. The model
  still chooses its next ordinary tool call; the transport does not automatically retry.
- **Sharing:** a Report is published as an immutable version that members read; the owner can grant
  viewer access and create revocable share links for signed-in workspace members. Viewers refresh
  and filter without a model call.

## Context

| Part | Content | Cached |
|---|---|---|
| Instructions | the latest [Answer instructions](../backend/skills/answer/v6.md), currently v6: how to work, context for every number, writing the answer, the submitted SQL, follow-ups, reports. Tool-specific rules (chart suggestions, `edit_report` changes, period slots) live in each tool's own description, so they arrive only with the tools that use them | yes |
| Dataset | the Dataset knowledge capsule (`context/knowledge.py`), the same one the direct-model setup gets | yes |
| Preferences | active Lasting preferences in scope | no |
| History | earlier questions and Answers (text, SQL, up to about 50 result rows), within a budget, oldest dropped first | no |
| Report | when the conversation is about a Report: every view's id, title, SQL, Reading and label, plus the period and filters | no |

The prompt builder records a context manifest on every call.

## Evaluation

Judgments about Answer quality run outside the product, in
[the evaluation harness](../backend/evaluation/).

- **Where:** `backend/evaluation/arms/`. `python -m backend.cli control-arm run` runs EtchBI and
  a direct-model control on the same cases, and `rescore`, `report` and `verify-references`
  work on the results. Live runs are manual, need your own data copy and call a paid model.
- **Scoring:** judgment checks (reference results, numbers in the text present in the result,
  period correctness, headline numbers with a comparison) score each setup.
- **Release targets:**
  - EtchBI at or above the direct model on every case;
  - zero empty answers, zero answers lost to charts, zero views outside the selected period;
  - chat median within 1.5× the direct model;
  - a 4-view report in 90 s or less.

The chat timing target has not been met. See [measured timing](../README.md#measured-timing).

## Complete-answer saving

Answer-footer Keep preserves all placed visuals and the original narrative as one Kept Answer.
Each visual also has its own Keep and Add to report actions. Complete multi-visual saves use
a group of version-bound Pin recipes; Report Tiles remain individual Pins. Add all to report
creates separate views through one atomic model edit, with one receipt and Undo.
Complete Answer saving preserves the full Answer and its compatibility with existing saved content.
