# EtchBI

EtchBI lets a workspace ask questions of a single database table, view or imported snapshot,
keep the Answers worth keeping and assemble them into Reports. This glossary is the product's
domain language; read it before naming anything new. The rule behind it: the model writes the
Answer, and EtchBI formats, saves and shares it.

## Language

### Core terms

**Dataset**:
One configured table, view or file snapshot with a semantic layer. An admin can review and
edit the definitions. The Configurator provides model-assisted setup.

**Connection**
A workspace's stored access to PostgreSQL or StarRocks. A file Dataset uses its own managed
reader inside the installation. The user sees a file snapshot in place of database settings.

**File snapshot**
The selected rows from an approved upload. A refresh reuses the stored rows. Replacing the
file changes the data for the same Dataset.

**Portable Report**
A dated `.etchbi.json` snapshot with rows, definitions and views. It opens locally in the
offline viewer. An admin can separately import it as a Dataset and private Report.

**Configurator**:
The agent that profiles a newly connected table and conducts a one-question-at-a-time
clarification conversation to author the Dataset's semantic layer.

**Insight agent**:
The model session that answers a chat turn. It explores with read-only `SELECT` SQL as often as it
needs, then submits an **Answer**. The same session builds and edits **Reports**.
_Avoid_: dashboard authoring agent, builder, planner (retired: there is one model session, not a
separate agent per surface).

**Answer**:
What the model submits to finish: its markdown text and the **Visuals** placed in it. Everything
EtchBI shows, keeps or shares (chart, table, tile, report view) is derived from the Answer
afterwards; nothing EtchBI does may reshape or discard it.
_Avoid_: response, widget output.

**Visual**:
One query and an optional Chart suggestion, placed at a point in an Answer's text. The **answer
visual** is the one the Answer rests on. EtchBI runs each query and draws it from the result.

**Conversation**:
The analytical thread on a Dataset: the user's questions and the model's Answers, in order.
_Avoid_: chat (as a destination name).

**Pin**:
One saved visual and its versioned query recipe, which re-runs without a model call. A single-visual
Kept Answer is a Pin; a complete multi-visual Kept Answer groups ordered Pins and preserves the
original Answer markdown and provenance. A Report Tile still places one Pin.

**Kept Answer**:
An Answer kept on its own, exactly as written. Keeping the complete Answer preserves its narrative
and every placed visual as one library item. Keeping an individual visual preserves that visual
and its associated explanation. Refresh runs the saved recipes without rewriting the original
narrative. Keeping never changes the Answer.
_Avoid_: saved query, snapshot.

**Verified Answer**:
A Kept Answer an authorized person has promoted as a trustworthy example. It reads as needing
re-verification whenever the Dataset's semantic layer has changed since.

**Chart suggestion**:
An optional hint on a Visual or Report view naming a chart type and which result columns to plot.
A named column that the result lacks goes back to the model as a tool error. With no suggestion,
EtchBI picks a chart from the result's shape (falling back to a table). Every number on a chart
comes from the result rows. The model may supply titles, labels and a static note.

**Widget**:
A typed renderer for a Tile: single number, line, bar, table, pivot table or section heading.

**Pivot table**:
A table Widget that groups detail rows under a dimension and shows **subtotal** and
**grand-total** rows with emphasis, plus derived ratio columns. Aggregation is computed in SQL,
and each row is marked as detail, subtotal or total. Distinct from the flat table Widget.

**Section heading**:
A dataless, full-width Widget (eyebrow/title styling, no card chrome) placed between tile groups
so a dense Report reads as a document. The only Widget exempt from "tiles are visualizations."

**Named (derived) metric**:
A reusable measure defined **once** in the semantic layer as a name, an expression and a format,
and referenced by name across views — e.g. **C2D** = clicks ÷ FTDs. Authored by the agent or an
admin (never end users). Always written as a ratio of sums so it recomputes total-over-total at
subtotal and grand-total rows, never averaged across detail rows.


**Dataset knowledge capsule**:
The selection of the canonical semantic layer and profiler facts that the model reads: mandatory
relation and safety facts plus the columns, metrics, glossary, time, filter and data-quality
facts. The semantic layer stays the canonical record; the capsule is a selection over it, never a
replacement.

**Lasting preference**:
Something the user asked EtchBI to remember (e.g. "always use weekly grain"), saved when the user
says it and scoped to the conversation, the report, or the user on that Dataset. The user can
list, correct and forget them. It is the only remembered context besides the conversation itself.
_Avoid_: structured memory, conversation memory (retired: the automatic copying of each turn's
assumptions and results into memory, picked by word overlap).

**Conversation history**:
What the model reads of earlier turns: the user's questions and the model's earlier Answers (text,
SQL and a capped sample of result rows), within a budget. When the conversation is about a Report,
the Report's current views are always included in full.

**Context manifest**:
The record EtchBI keeps for every model call of exactly what the prompt contained: which parts,
their versions, their token cost, and what was omitted or truncated. It is how a change in cost or
behaviour is attributed to a cause.
_Avoid_: context compiler (retired: a single assembly seam with selection policies; the prompt is
now short instructions plus the Dataset knowledge capsule, preferences and history).

**Result preview** (vs **full result**):
Two different things a SQL run produces. The **result preview** is the small, capped,
explicitly-labelled row sample the model reasons over ("rows 1–20 of 374 — a preview, not a row
limit"). The **full result** (up to the 10k cap) is what a chart or table is actually drawn from.
_Avoid_: "result sample" used for both jobs.

**Narration** (vs **answer text**):
Two different things the model produces. **Narration** is its interstitial reasoning text as it
works ("excluding General, grouping by sitemap then operator"); it belongs in the **thinking
trace**, never in the answer. **Answer text** is the deliberate final markdown, which arrives
whole with the Answer. _Avoid_: canned trace lines like "I'm checking the underlying data before I
answer."

### Reports

**Report**:
A Dashboard that was built and is changed by conversation: the model explores, submits every view
at once, and later edits come from the same conversation with the whole Report in front of the same
model. **The same object as a Dashboard**: no separate entity and no separate layout mode.
User-facing name: **Report**.
_Avoid_: plan, brief, builder (retired: there is no plan, confirmation step or per-view build).

**Dashboard**:
A grid of Tiles scoped to one Dataset, with a shared Control bar. Anything shown on a Dashboard is
a Pin placed as a Tile.

**Tile**:
One placed Pin on a Dashboard grid, rendered by a Widget.

**Tile title**:
The concise, declarative headline of a Tile (a noun phrase such as "Daily clicks & FTDs", never
the originating question). Authored by the model as its own field, shown **once** in the card
header, and inline-editable by the user. A title the user edited is never overwritten by a later
edit. _Avoid_: using the question as the title; rendering a title both in the card header and
inside the Widget body.

**Report view**:
One view of a Report: a title, one SQL query, a one-line reading and an optional Chart suggestion.
A comparison is ordinary rows in that one result (e.g. one row per squad per month), drawn side by
side by the chart.

**Reading**:
The model's text for an Answer or Report view, kept exactly as written and labelled with what it
was written for (date written, period, filters). Charts and tables always show current data; when
the current selection or data no longer match the label, the Reading is marked as written for a
different selection and offers **Update reading**, the only step that calls the model again. It
rewrites the Reading only; the view's title stays.
_Avoid_: prose template.

**Add to report**:
Putting a chat Answer into a Report. It is always a Report edit made by the model, which rewrites
the Answer's SQL against the Period control (with its previous period) unless the period does not
apply, and writes the view's Reading from the view's own rows (the request carries the Answer's
question and SQL, not its text). It is the only way an Answer enters a Report.

**Report edit**:
One model call that applies a requested change to a Report as a list of changes: add a view,
update view N, or remove view N. Views not named are not re-run or reworded, and the user's layout
and renamed titles stay. Each edit is recorded as a Dashboard operation, so it appears in the
timeline and can be undone. Mechanical changes (drag, resize, rename, adding a Filter) are direct
actions with no model call.
_Avoid_: targeted op (retired: one tool per action).

**Dashboard operation**:
One typed record per structural edit, by the model or by hand, carrying the state before and after
so undo and the timeline never depend on prose summaries. It has a source (model or manual) and a
status (applied, undone, failed or no-op). A no-op or failed edit is still recorded, so a request
the system heard never vanishes silently.
_Avoid_: inferring history from conversation text.

**Operation summary**:
The completion text for an edit, generated from the operation's outcome rather than from tile
counts: a rename reads "Renamed tile", never "Built 0 tiles".

**Edit** (vs **View**):
A Report's two states. **View** consumes it; **Edit** is direct manipulation of tiles, layout,
controls and titles. Changes asked for in words are made in the conversation, not in a separate
panel. _Avoid_: Edit with AI, authoring panel (retired).

**Selected tile**:
A tile the user pointed at so that "make this weekly" or "ask about this" refers to it; the
selection is visible in the conversation.

**Initial layout**:
Where EtchBI first places the views of a Report: reading order (KPIs, trends, breakdowns, tables),
with new views going to the end. It is a starting point on a free-placement grid, and a tile the
user moved stays where they put it.
_Avoid_: seeded structure.

### Controls

**Control bar**:
The Report-level strip holding the **Period control** and any **Filters**: a saved selection that
re-runs every view's SQL at view time, with no model call.
_Avoid_: filter bar; parameter (retired: controls that swapped expressions inside the model's SQL).

**Period control**:
The date control every Report has when its Dataset has a main date column. It sets the selected
period and, with it, the equal-length **previous period** just before it. Each view states in its
own SQL how it uses the two, so comparisons move with the selection. Its default is the period the
user asked for: a fixed range when they named one ("August 2026"), or relative to the **latest
data date** when they used relative wording ("last month").
_Avoid_: reporting period, date range preset.

**Previous period**:
The period of equal length immediately before the selected period; the baseline every Report
comparison uses.

**Latest data date**:
The most recent date in a Dataset's main date column, the anchor that relative periods resolve
against (not the wall-clock "today"). Stored on the Dataset and refreshed by a daily job.

**Filter** (population filter):
A control that narrows the population every view reads (e.g. only North Hub and South Hub),
applied before any totals or rates are computed. Anyone can add one from the Control bar at any
time, choosing from the Filter candidates; the model may also add one when the request implies it.
A view whose own SQL already fixes that column is left unchanged and shows that it is not
affected. EtchBI never removes a condition the model wrote.

**Filter candidate**:
A column the add-control picker may offer as a **Filter**. The candidate set is grounded in the
real table schema and profiler cardinality (any low or moderate cardinality, non-measure column),
labelled via the semantic layer where one exists, not limited to hand-curated semantic dimensions.
High-cardinality free text and IDs are excluded. _Avoid_: equating "filterable" with "named in the
semantic layer."

**Scope marker** (per-tile):
A small, quiet per-tile indicator shown **only when a tile diverges from the Control bar**: **not
affected** (the tile's own SQL fixes the filtered column, or it has no date column) or **failed**
(the control errored on this tile). The Control bar is the single source of truth for the active
scope, so a tile never restates a control it is honouring. _Avoid_: per-tile pills that echo the
global scope.

**Result-shaped widget**:
A table or pivot table whose columns come from the SQL result itself, not from a declared list,
so a column-key mismatch cannot happen. _Avoid_: "frozen columns" (the columns are derived, not
declared).

**Column overlay**:
The presentation applied on top of result-shaped columns: labels, number formats, hidden columns,
conditional formatting. The columns themselves always come from the SQL result.

**Measure format**:
The human presentation of a numeric measure: percent for rates and ratios, grouped thousands for
counts, currency or duration where the semantic layer says so. EtchBI applies a deterministic
default (a 0–1 rate column renders as `%`, integer measures get thousands separators) so a raw
float such as `0.00322580645161290323` is never shown.

### Evaluation

**Benchmark**:
The side-by-side comparison, in the evaluation harness, of the direct model (the **control arm**)
and EtchBI on the same cases, run on live data. It is where every judgment about quality lives:
numbers in the text exist in the result, the period is right, a headline number has a comparison.
Cases assert invariants, not exact SQL, prose or layout, and a model judge is never the sole
authority on numerical correctness. These checks never run in the product.
_Avoid_: quality matrix, quality gate in the product, efficiency policy (retired).

**Control arm**:
The direct-model setup the benchmark measures EtchBI against: the same model given the Dataset
directly, with short instructions and two tools. EtchBI must be at or above it on every case.

### Surface vocabulary

**Verdict, cause, blast radius, fix**:
The order a diagnostic surface answers in: what state is this in, why, what is damaged downstream,
and the one action that resolves it. Applied to connection detail, and the shape every
incident-style surface should follow.

**Incident** (vs **failure row**):
Failures sharing an error fingerprint, collapsed into one thing that broke, with one blast radius
and one bulk action. A lone failure is deliberately *not* an incident.

**Silence as a status**:
A healthy or ready object gets **no badge**: no pill on a ready dataset, no badge on a reachable
connection, no pill on a completed job. Colour is reserved for what needs a person. _Avoid_: a
status column that says "Ready" nine times and carries no information.

**Untested** (vs **healthy**):
An unprobed connection is *unknown*, not fine. "All healthy" over never-probed rows is the exact
dishonesty a health surface exists to remove.

**Inherited failure**:
A dataset on a broken connection reads as `Blocked · connection`: attributed upstream, one
incident, one alarm. Conditions the outage does not explain (drift, no semantic layer) outrank it,
because they still need a person.

**Receipt** (vs **transcript**):
A completed edit reports what happened and what landed on the canvas, bound to real object ids,
once. It does not replay the work as a transcript.
