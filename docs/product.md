# EtchBI product specification

This is the one product spec. It says what EtchBI does for the people who use it. How it is built
is in [architecture.md](architecture.md), and the words are defined in [CONTEXT.md](../CONTEXT.md).

## What EtchBI is

EtchBI lets a team ask business questions of one Dataset at a time. An admin connects
PostgreSQL or StarRocks, chooses a table or view, or imports a file. People with access
can ask questions, keep Answers and build Reports. Saved queries run against the live
database or the last approved file snapshot. The standalone viewer opens portable
Reports offline.

**The rule: the model writes the Answer; EtchBI formats, saves and shares it.** EtchBI never
reshapes, rewrites or discards what the model produced. It blocks only what is mechanically wrong
(unsafe SQL, SQL that fails). Judgments about quality are measured in the evaluation harness, not
enforced inside the product.

The aim of the product: for the same question, EtchBI's answer should be at least as good as
giving the same model the data directly, and it should come with what a model alone cannot
give you: governed access, a memory of what the data means, answers you can keep and re-run, and
reports you can share. This is a design target, not a claim about accuracy.

## Who uses it

EtchBI is a workspace product. One organization owns one or more connections, and people are
invited in; there is no public sign-up.

New accounts require a password of at least 12 characters. Password sign-in and
joining with an existing account share a temporary limit after repeated failures.
Everyone can change their password or add an authenticator with backup
codes. The installation operator can issue a temporary password reset code.
A password reset leaves an enrolled authenticator in place. Security changes
end all browser sessions and assistant grants for that user.
See [account protection and recovery](../deploy/account-recovery.md).

| Role | Can |
|---|---|
| **Admin** | Manage the workspace, members, connections, Datasets and semantic layers; read everything, including traces, the audit log and operations data |
| **Member** | Chat with the Datasets they have been granted, keep Answers, build and edit Reports, share them |
| **Viewer** | Read Reports they have been given access to |

Access to a Dataset is also granted per person (can view, can chat), on top of the role. EtchBI is
a desktop product; the supported browser viewport is 1440 x 900 and up.

## Connecting data

1. **Connect a database.** An admin chooses PostgreSQL or StarRocks and tests a dedicated
   reader. EtchBI checks its grants and read access before saving encrypted credentials.
   Failed checks explain what to change. See the [data source guide](../deploy/data-sources.md)
   for engine-specific setup and the [threat model](threat-model.md) for limitations.
2. **Pick a table or view.** Each one becomes a **Dataset**. A connection can have many.
3. **The Configurator builds the semantic layer.** It profiles the table (row counts, types,
   value distributions, ranges), then asks the admin one clarification question at a time: what
   an enum means, how soft deletes work, which timestamp is canonical, the units, how the table
   is used, the business terms. Each question offers suggested answers, with free text for
   corrections and an unsure option when the admin may need help. Each question and each choice
   stays focused on one decision, with examples grounded in the selected table. This becomes the
   Dataset's **semantic layer**: descriptions,
   glossary, clarifications, named metrics such as a conversion ratio, and the main date column.
   It can be resumed if the admin leaves, and starter questions for the Dataset are generated.
4. **The admin can edit the semantic layer** afterwards, section by section. EtchBI never changes
   it silently.
5. **Sample mode.** A workspace can try a preconfigured Dataset with synthetic data and a
   four-view Report without external credentials.

Read queries use the Connection's native parser and a bounded read-only account. Each
workspace Connection has separate pooled access. The ordinary query timeout is 30 seconds
and the row cap is 10,000.

### Files and portable Reports

An admin can upload a CSV, TSV, visible XLSX sheet, digital PDF table or page text, or a
portable Report. The installation previews the selection, column names, types and sample
rows. Confirmation creates one Dataset with editable definitions. An ordinary file can also
start a private Report based on a calculation and optional grouping. A portable Report supplies
its own views, grain and glossary. Neither route needs a model. Model-assisted setup remains a
separate choice with [provider disclosure](provider-data-flow.md).

File refresh uses the stored rows. An admin can replace compatible rows after review,
preserving the Dataset, access grants, definitions and saved queries. Work that depends on a
file, including recoverable work, blocks permanent removal.

With no install, a user can keep analysis in an approved session or open an approved
`.etchbi.json` export in the offline viewer. Its controls recompute figures locally. The viewer
has no live connection or workspace sharing. See the [managed guide](../deploy/claude-code-report.md).

### Asking from another assistant

A signed-in user chooses **Connect an assistant** from the workspace menu.
With Read access, the assistant can find permitted Datasets, Kept Answers
and published Reports. A supporting host can show an interactive Report
card alongside a link. Its controls inspect the result already in chat.
The browser checks the signed-in user's permissions when opening the link.

An analyst with Dataset chat and an Analyze token can inspect approved
fields and request bounded calculations. Draft access also lets an editor
ask the assistant to create a private, refreshable Report. The link opens
the draft in EtchBI for review. Sharing, publication and editing existing
Reports stay in EtchBI. A Viewer can only issue Read tokens. Optional ChatGPT
sign-in grants Read. Users can revoke a connection from the same menu.
[Setup by client](../deploy/mcp-connector.md)

### When the data changes

EtchBI checks connected database Datasets daily and when their settings open. New columns are offered for adoption.
Changed columns raise a warning. Removed columns mark the affected parts of the semantic layer as
invalid while preserving the user's work, and ask for reconfiguration. EtchBI never rewrites the
semantic layer on its own.

## Conversations

A **Conversation** is a thread on one Dataset. The user asks a question; the model explores the
data with SQL as often as it needs to; the user watches a live trace of what it is doing (each
query and its row count); then the **Answer** arrives.

- **An Answer is the model's text with the visuals placed in it.** The text is shown exactly as
  written. Each visual is a query and an optional chart request. EtchBI draws it from the query's
  full result, and picks a chart from the shape of the data when none is requested. A request
  that names a missing column goes back to the model to fix. Every number on a chart is a number
  from the result.
- **A turn never ends empty.** If the model fails or runs out of budget, the user gets a plain
  message and the work so far stays in the trace.
- **Leaving a running Answer.** An accepted Answer continues when its live connection closes.
  Reopening the Conversation shows its saved pending state and checks for completion. Continuing
  in the background closes live progress without cancelling the request. After three minutes,
  automatic status checks stop and the user can reload its status explicitly. A historical
  interrupted question offers an explicit way to put it back in the composer; it is never resent
  automatically. This does not promise completion across an API process crash.
- **Conversations continue.** The model sees earlier questions and Answers, including their SQL
  and a sample of their rows, so "now break that down by region" works. Follow-up suggestions
  are offered.
- **Lasting preferences.** Telling EtchBI to remember something ("always use weekly grain") saves
  a preference for the conversation, the Report or the person. It can be listed, corrected and
  forgotten.
- **Feedback.** Thumbs up or down on an Answer, with a reason (wrong number, wrong
  interpretation, bad visual).
- **View trace.** Admins can open any Answer's full trace: the reasoning, every query and result,
  cost and feedback. The bar is to answer "why did it say that" in under 30 seconds.
- Conversations are saved, titled automatically, and can be deleted and restored within 30 days.

## Kept Answers

Any Answer can be **kept** exactly as written: its text, queries and charts. A single visual
can be kept too. A Kept Answer re-runs its fixed SQL to show current data, with no model call. It can be refreshed on a schedule,
paused, opened back in its conversation, put in a Report, archived or deleted.

- Changing what a Kept Answer means (its SQL, its period or the semantic layer it was written
  against) creates a new version and keeps the old one. Refreshing, retitling or pausing does not.
- An authorized person can promote a Kept Answer to **Verified**. It reads as needing
  re-verification if the Dataset's semantic layer has changed since.
- If the data under a Kept Answer drifts, it says so rather than failing silently.

## Reports

A **Report** is a set of views on one Dataset, laid out on a grid, with a shared control bar. It
is the same object as a Dashboard.

**Building.** The user asks for a report in a conversation ("a weekly signups report by squad,
August against July"). One model session explores the data and submits every view at once. The
Report appears on the canvas beside the conversation. There is no plan to approve first and no
per-view build step.

**Editing.** Changes are asked for in the same conversation: "make view 2 weekly", "drop the
revenue view", "add that to the report". Each is a **Report edit**: a list of add, update and
remove changes. Views that are not named are not touched, and the user's layout and renamed
titles stay. Every edit is recorded as an operation in a timeline and can be undone. **Add to
report** from a conversation is an edit too: the model adjusts the Answer's SQL to the Report's
period and then adds it unchanged.

Moving, resizing, renaming, removing and adding a filter are direct actions on the canvas and
never call the model. Tiles the user has placed stay where they are.

**Every number has context.** Every Report on a Dataset with a main date column carries a
**Period control**: the selected period and the equal-length **previous period** before it. Views
use both, so a headline number sits next to what it is compared with. The default period is
what the user asked for: a named period ("August 2026") stays fixed, and relative wording ("last
month") follows the latest date in the data.

**Population filters.** Anyone viewing a Report can add a filter on a column (for example only
North Hub and South Hub). It applies to every view's reads of the table before any totals or
rates are computed. If a view's own SQL already fixes that column, it is left as written and
shows that it is not affected by the filter. EtchBI never removes or rewrites a condition the model
wrote. A viewer's selections last for their session; saving a default is a separate editor
action.

**Readings.** Each view keeps the model's text as written. The information panel identifies
its period and filters. It warns when the selection is different or the result changed for the
same selection. For older Readings, a later refresh may be the only evidence available. The
panel then explains that the figures may have changed. Editors can choose **Update reading**
to ask the model for a new explanation of that view. After refreshing one view in the
editor, this action runs the query again and saves the new text in the draft. Reopening
the Report returns to the saved figures. Use **Refresh draft** in **Refresh & history**
to update those figures for a Report that already has a publication.

**Refreshing and viewing never call the model.** A Report can initially show a retained result.
Changing the period or applying a filter runs the saved SQL for that selection; an explicit view
Refresh requests fresh data even at the saved default selection. A failed refresh keeps the last
successful result, names the affected Dataset, and identifies the selection that produced the
displayed result. The controls continue to show the requested selection. If current data exists
but the comparison baseline does not, the view shows the available data and explains the missing
comparison.

**Publishing and viewing.** An editor publishes a Report in one step, which stores an immutable
snapshot of its layout, controls and views. Viewers see the last published snapshot, not an
editor's draft. Editors can compare the draft with the publication. **Refresh draft** reruns
the draft's queries. **Refresh published** updates the figures in the current publication
without publishing changes to the draft. Restoring a published version creates a new draft.

## Sharing and export

- An editor can keep a Report private or share it with its Dataset audience. Named grants for
  a private Report give access to the published version. A Member who created a private Report
  also needs current Dataset access to open or edit it, even before first publication.
  Named grants require Dataset access and confer no rights to the draft, authoring chat or
  version history. Dataset chat rights are
  independent of Report access. Removing Dataset access pauses existing named grants. An
  editor can remove a paused grant before Dataset access returns. The sharing dialog shows
  who can read or edit now and what saving a different audience would change.
- Revocable share links open the published Report for **signed-in members of the workspace
  only**. They require a publication. The first publication retires any links an older version
  created for an unpublished draft. Links issued for a publication follow later publications
  until they expire or are revoked. A workspace link works independently of named grants
  and Dataset access. Choosing Private or removing a named grant leaves active links in place.
- A viewer can export a view's data as CSV, and a published Report as PDF. Exports reflect what
  the person is authorized to see. A live share link supports these exports for signed-in members of
  its workspace, using the published version only; revocation applies to fresh export requests.

## Administration and trust

- **Workspace.** Members and invitations, roles, per-Dataset access, and a customer-facing audit
  log of governance, lifecycle and permission changes (exportable as CSV).
- **Jobs and health.** Admins see failures grouped into incidents, with retry and cancel, and
  per-connection health history and blast radius.
- **Cost and operations.** Every model call is recorded (model, tokens, cost, purpose, and what
  context it saw). The development
  stack can also provision an admin-only operations Dataset over EtchBI's own metadata. The
  install stack does not enable it.
- **Errors are honest.** Customer-database failures are reported against the affected Dataset;
  nothing is shown as healthy that was never checked.
- **Versioned everywhere.** Anything stored carries the version of the instructions, catalog and
  semantic layer it was made with. Older saved items keep working.

## How we know it is good

A benchmark in the evaluation harness compares EtchBI with the same model given the Dataset
directly. The release targets are: at or above the direct model on every case; no empty answers,
answers lost to a chart problem or views outside their selected period; a chat answer within 1.5
times the direct model's median time; and a four-view Report in 90 seconds or less. These are
targets. The chat timing target has not been met. See [measured timing](../README.md#measured-timing)
and [Limitations](../README.md#limitations).

## Out of scope

- Additional database engines, joins across tables in one Dataset and cross-Dataset Reports.
- Hosted file uploads, OCR, live synchronization of local files and automatic access to tools
  configured in other applications.
- Model transports beyond the provider choices in Workspace settings, retrieval or vector search, fine-tuning and learning from feedback
  without review.
- Row- or column-level security at run time; SSO, SCIM, custom roles or groups; public sign-up,
  email verification, email-based password recovery or mandatory organization-wide MFA.
- Forecasting, cohorts or funnels as built-in features; map, Sankey, scatter or treemap charts;
  free-form chart rendering.
- Real-time co-editing; scheduled email digests; embeddable or public indexable dashboards.
- A public API; mobile or tablet layouts; multiple regions; billing, usage limits and white
  labeling; an in-product docs chat.
- Customer-facing quality scores. Quality scoring stays in the evaluation harness.


## Complete-answer saving

Answer-footer Keep preserves all placed visuals and the original narrative as one Kept Answer.
Each visual also has its own Keep and Add to report actions. Complete multi-visual saves use
a group of version-bound Pin recipes; Report Tiles remain individual Pins. Add all to report
creates separate views through one atomic model edit, with one receipt and Undo.
Complete Answer saving preserves the full Answer and its compatibility with existing saved content.
