/**
 * Connection detail — the pure derivation layer behind the redesigned
 * connection detail page.
 *
 * The verdict block, the probe sparkline, the facts strip, per-dataset
 * status + routing, the relations (Tables tab) index, the removal blast
 * radius, and the keyboard map all live here as I/O-free functions so they
 * can be unit-tested directly. `ConnectionDetailPage` owns only view state +
 * wiring — it never decides *what* a state means, only how to paint it.
 *
 * House rule carried over from `connectionIndex.ts`: never fabricate a fact
 * we weren't given. A missing timestamp, version, or count renders as an
 * honest placeholder (an em-dash, a clause dropped entirely) — never a
 * guessed default. This page exists specifically to stop a broken connection
 * from looking identical to a working one; the same discipline applies to
 * every derived string here.
 */

import type { CapabilityString } from '@/lib/capabilities'
import { routePath } from '@/lib/routePolicy'

import type {
  ConnectionActivityEvent,
  ConnectionDatasetSummary,
  ConnectionDetail,
  ConnectionEngine,
  ConnectionHealthStatus,
  ProbeBucket,
  ProbeHistory,
  SchemaRelation,
} from './api'
import { diagnoseConnection } from './connectionDiagnosis'
import { databaseSettings, engineLabel } from './connectionEngine'
import {
  formatLatency,
  formatRelativeQuery,
  healthLabel,
  type HighlightSegment,
  highlightSegments,
  normalizeQuery,
} from './connectionIndex'

// re-exported so callers of this module don't also need to import
// connectionIndex just to type a search box.
export type { ConnectionActivityEvent, HighlightSegment }

// ── shared formatting helpers ───────────────────────────────────────────────

function plural(count: number, singular: string, pluralForm?: string): string {
  return `${count} ${count === 1 ? singular : (pluralForm ?? `${singular}s`)}`
}

/** `"14:02"` — the viewer's local time. This is a headline about *when an
 * outage started*, read by a human deciding how urgent it is; a UTC clock
 * would make a UTC-3 reader misjudge a 14:02 UTC failure as having started
 * three hours later than it did. Getting this wrong is the exact
 * misdiagnosis this page exists to prevent, so it outranks the convenience
 * of a timezone-agnostic fixture. */
function formatClock(iso: string): string {
  const parsed = new Date(iso)
  const hh = String(parsed.getHours()).padStart(2, '0')
  const mm = String(parsed.getMinutes()).padStart(2, '0')
  return `${hh}:${mm}`
}

const MONTH_ABBREVIATIONS = [
  'Jan',
  'Feb',
  'Mar',
  'Apr',
  'May',
  'Jun',
  'Jul',
  'Aug',
  'Sep',
  'Oct',
  'Nov',
  'Dec',
]

/** `"Mar 12"` — local month/day, no year. Same reasoning as `formatClock`:
 * this backs a credential-rotation claim a human uses to rule auth in or
 * out, so it has to agree with the clock the reader actually lives on. */
function formatShortDate(iso: string): string {
  const parsed = new Date(iso)
  return `${MONTH_ABBREVIATIONS[parsed.getMonth()]} ${parsed.getDate()}`
}

/** `"3 h 32 m"` below an hour becomes just `"32 m"`. Null-safe via the caller. */
function formatDurationSince(startMs: number, now: number): string {
  const totalMinutes = Math.max(0, Math.round((now - startMs) / 60_000))
  const hours = Math.floor(totalMinutes / 60)
  const minutes = totalMinutes % 60
  return hours > 0 ? `${hours} h ${minutes} m` : `${minutes} m`
}

function parseMs(iso: string | null): number | null {
  if (!iso) return null
  const parsed = Date.parse(iso)
  return Number.isNaN(parsed) ? null : parsed
}

// ── verdict ──────────────────────────────────────────────────────────────

export type VerdictTone = 'failed' | 'warn' | 'healthy' | 'untested'

export type VerdictActionId =
  | 'retry'
  | 'update-credentials'
  | 'copy-error'
  | 'copy-grant-sql'
  | 'retest'
  | 'test-now'

export interface VerdictAction {
  id: VerdictActionId
  label: string
  tone: 'primary' | 'default'
}

/**
 * The design's note 07 as data: the remedy offered always matches the error
 * code, and exactly one action per failure kind is primary. Healthy carries
 * no actions — there's nothing to fix.
 */
const VERDICT_ACTIONS: Record<ConnectionHealthStatus, VerdictAction[]> = {
  unreachable: [
    { id: 'retry', label: 'Retry connection', tone: 'primary' },
    { id: 'update-credentials', label: 'Update credentials', tone: 'default' },
    { id: 'copy-error', label: 'Copy error', tone: 'default' },
  ],
  auth_failed: [
    { id: 'update-credentials', label: 'Update credentials', tone: 'primary' },
    { id: 'retry', label: 'Retry connection', tone: 'default' },
    { id: 'copy-error', label: 'Copy error', tone: 'default' },
  ],
  // The comp also drew an "Accept the risk" button. EtchBI has nowhere to
  // persist that decision, so the control would forget the moment the page
  // reloaded and the warning would return — a button that lies about what it
  // did. Dropped until there is a field behind it; the warning stays visible,
  // which is the safer failure.
  missing_select: [
    { id: 'copy-grant-sql', label: 'Copy grant SQL', tone: 'primary' },
    { id: 'retest', label: 'Re-test', tone: 'default' },
  ],
  read_write: [
    { id: 'copy-grant-sql', label: 'Copy grant SQL', tone: 'primary' },
    { id: 'retest', label: 'Re-test', tone: 'default' },
  ],
  ok: [],
  slow: [],
  untested: [{ id: 'test-now', label: 'Test now', tone: 'primary' }],
}

/**
 * UX-006 Slice C item 3 — the management capability each verdict action
 * needs to actually succeed against the backend (see
 * `backend/api/routes/connections.py`): retry/retest/test-now all call
 * `POST .../test`, update-credentials opens the dialog that ends in
 * `PATCH .../{id}`, and copy-grant-sql calls `GET .../privilege-snippet` —
 * all three MANAGE_CONNECTIONS. copy-error is a clipboard-only read of data
 * already on the page, with no backend request behind it at all, so it has
 * no capability requirement.
 */
const VERDICT_ACTION_CAPABILITY: Record<VerdictActionId, CapabilityString | null> = {
  retry: 'manage_connections',
  retest: 'manage_connections',
  'test-now': 'manage_connections',
  'update-credentials': 'manage_connections',
  'copy-grant-sql': 'manage_connections',
  'copy-error': null,
}

/**
 * Filters a verdict's actions down to the ones this session can actually
 * complete. A role holding `view_connections` but not `manage_connections`
 * (e.g. Member) sees the read-only verdict — title, since-line, blast radius
 * — with no management action offered, rather than a button that would just
 * 403 on click.
 */
export function filterVerdictActions(
  actions: readonly VerdictAction[],
  hasCapability: (capability: CapabilityString) => boolean,
): VerdictAction[] {
  return actions.filter((action) => {
    const required = VERDICT_ACTION_CAPABILITY[action.id]
    return required === null || hasCapability(required)
  })
}

export interface ConnectionVerdict {
  tone: VerdictTone
  title: string
  sinceLine: string
  /** `connection.error_detail`, only ever populated when the tone is `failed`. */
  driverError: string | null
  /**
   * Failed: risk phrases ("6 datasets stale"). Healthy: neutral facts ("46 ms
   * round trip", "PostgreSQL 16.2"). Warn/untested: empty — nothing at stake
   * yet, or the risk is explained in prose (`note`) instead of counted.
   */
  blast: string[]
  actions: VerdictAction[]
  note: string | null
}

function verdictTone(health: ConnectionHealthStatus): VerdictTone {
  if (health === 'unreachable' || health === 'auth_failed') return 'failed'
  if (health === 'read_write' || health === 'missing_select') return 'warn'
  if (health === 'untested') return 'untested'
  return 'healthy'
}

function failureLabel(health: ConnectionHealthStatus): string {
  return health === 'auth_failed' ? 'Auth failed' : 'Unreachable'
}

function totalFailedProbes(probes: ProbeHistory): number {
  return probes.buckets.reduce((sum, bucket) => sum + bucket.failed_count, 0)
}

function buildFailedTitleAndSince(
  detail: ConnectionDetail,
  now: number,
): { title: string; sinceLine: string } {
  const label = failureLabel(detail.connection.health)
  const startIso = detail.probes.failing_since ?? detail.connection.checked_at ?? null
  const title = startIso ? `${label} since ${formatClock(startIso)}` : label

  const startMs = parseMs(startIso)
  const failures = detail.probes.consecutive_failures
  const durationClause = startMs !== null ? formatDurationSince(startMs, now) : null
  const failuresClause = failures > 0 ? plural(failures, 'failed probe') : null

  const sinceLine =
    durationClause && failuresClause
      ? `${durationClause} · ${failuresClause}`
      : (durationClause ?? failuresClause ?? 'no probe history yet')

  return { title, sinceLine }
}

function buildFailedNote(detail: ConnectionDetail): string | null {
  const { probes, credentials_updated_at: credentialsUpdatedAt } = detail
  const parts: string[] = []

  if (probes.last_success_at) {
    const latencyClause =
      probes.p50_latency_ms !== null ? ` at ${probes.p50_latency_ms} ms` : ''
    parts.push(`Last success ${formatClock(probes.last_success_at)}${latencyClause}.`)
  }

  // Only claim a verdict on auth-vs-network when we can genuinely order the
  // two events. Absent either timestamp, we say nothing rather than guess.
  const lastSuccessMs = parseMs(probes.last_success_at)
  const rotatedMs = parseMs(credentialsUpdatedAt)
  if (credentialsUpdatedAt && rotatedMs !== null && lastSuccessMs !== null) {
    if (rotatedMs <= lastSuccessMs) {
      parts.push(
        `Credentials unchanged since ${formatShortDate(credentialsUpdatedAt)}, so this reads as a network or host failure — not auth.`,
      )
    } else {
      parts.push(
        `Credentials were rotated on ${formatShortDate(credentialsUpdatedAt)}, after the last successful connection — this reads as an auth failure, not a network issue.`,
      )
    }
  }

  return parts.length > 0 ? parts.join(' ') : null
}

function buildFailedBlast(detail: ConnectionDetail): string[] {
  const { dataset_count, dashboard_count, failed_pin_refresh_count } = detail.blast_radius
  return [
    `${plural(dataset_count, 'dataset')} stale`,
    `${plural(dashboard_count, 'dashboard')} serving old numbers`,
    `${plural(failed_pin_refresh_count, 'pin refresh', 'pin refreshes')} failed`,
  ]
}

function buildHealthyBlast(detail: ConnectionDetail): string[] {
  const facts: string[] = []
  if (detail.connection.latency_ms !== null) {
    facts.push(`${formatLatency(detail.connection.latency_ms)} round trip`)
  }
  if (detail.connection.server_version) {
    facts.push(`${engineLabel(detail.connection.engine)} ${detail.connection.server_version}`)
  }
  facts.push(`${detail.blast_radius.dataset_count} datasets`)
  facts.push(`${detail.blast_radius.dashboard_count} dashboards`)
  return facts
}

export interface BuildVerdictOptions {
  now: number
  /**
   * Set when this verdict is being rendered immediately after a successful
   * retest of a previously-down connection. Never inferred from the payload —
   * the backend resets `consecutive_failures` on success, so there is no
   * reliable signal left to guess "just recovered" from after the fact.
   */
  justRecovered?: boolean
}

export function buildVerdict(
  detail: ConnectionDetail,
  opts: BuildVerdictOptions,
): ConnectionVerdict {
  const tone = verdictTone(detail.connection.health)
  const actions = VERDICT_ACTIONS[detail.connection.health]

  if (tone === 'failed') {
    const { title, sinceLine } = buildFailedTitleAndSince(detail, opts.now)
    return {
      tone,
      title,
      sinceLine,
      driverError: detail.connection.error_detail,
      blast: buildFailedBlast(detail),
      actions,
      note: buildFailedNote(detail),
    }
  }

  if (detail.connection.health === 'missing_select') {
    const diagnosis = diagnoseConnection(detail.connection)
    return {
      tone,
      title: diagnosis.headline,
      sinceLine: detail.connection.checked_at
        ? `checked ${formatRelativeQuery(detail.connection.checked_at, opts.now)}`
        : '',
      driverError: null,
      blast: [],
      actions,
      note: diagnosis.detail,
    }
  }

  if (tone === 'warn') {
    const title =
      detail.relation_count !== null
        ? `Role can write to ${plural(detail.relation_count, 'table')}`
        : 'Role has write access'
    return {
      tone,
      // We don't track the moment a role's privileges changed — only that it
      // currently has more than it should — so this is deliberately generic
      // rather than a fabricated "since <date>".
      sinceLine: 'since it was added',
      driverError: null,
      blast: [],
      actions,
      note: "EtchBI only ever reads, but a writable role means a bad query plan can't be ruled out by policy.",
      title,
    }
  }

  if (tone === 'untested') {
    return {
      tone,
      title: 'Not tested yet',
      sinceLine: 'no probe history yet',
      driverError: null,
      blast: [],
      actions,
      note: null,
    }
  }

  // healthy (ok / slow) — "read-only role confirmed" is safe to assert
  // unconditionally here because `read_write` is carved out as its own
  // ConnectionHealthStatus specifically for when that check fails (see
  // api.ts). Landing on `ok`/`slow` is only possible when the backend's
  // read-only check already passed, so this title has evidence behind it,
  // not an assumption.
  const sinceLine = detail.connection.checked_at
    ? `checked ${formatRelativeQuery(detail.connection.checked_at, opts.now)}`
    : 'not checked yet'

  let note: string | null = null
  if (opts.justRecovered) {
    const failed = totalFailedProbes(detail.probes)
    note =
      failed > 0
        ? `Recovered after ${plural(failed, 'failed probe')}. Stale datasets refresh on their next scheduled run — or force it from the list below.`
        : 'Recovered. Stale datasets refresh on their next scheduled run — or force it from the list below.'
  }

  return {
    tone,
    title: 'Reachable · read-only role confirmed',
    sinceLine,
    driverError: null,
    blast: buildHealthyBlast(detail),
    actions,
    note,
  }
}

// ── probe sparkline ─────────────────────────────────────────────────────────

export type SparkBarTone = 'ok' | 'failed' | 'empty'

export interface SparkBar {
  tone: SparkBarTone
  heightRatio: number
}

export interface SparklineResult {
  bars: SparkBar[]
  /** Formatted clock time of the oldest bucket. `null` when there's no history. */
  axisStart: string | null
  /** Always `"now"` when there's history — the strip is always "up to now". */
  axisEnd: string | null
  hasHistory: boolean
}

function bucketTone(bucket: ProbeBucket): SparkBarTone {
  const total = bucket.ok_count + bucket.failed_count
  if (total === 0) return 'empty'
  return bucket.failed_count > 0 ? 'failed' : 'ok'
}

/**
 * An empty probe history renders as an honest empty state, never a fake flat
 * line pretending the connection has always been fine — that's exactly the
 * failure mode this page exists to fix.
 */
export function buildSparkline(probes: ProbeHistory): SparklineResult {
  if (probes.buckets.length === 0) {
    return { bars: [], axisStart: null, axisEnd: null, hasHistory: false }
  }

  const totals = probes.buckets.map((bucket) => bucket.ok_count + bucket.failed_count)
  const max = Math.max(1, ...totals)

  const bars: SparkBar[] = probes.buckets.map((bucket, i) => ({
    tone: bucketTone(bucket),
    heightRatio: totals[i] === 0 ? 0 : totals[i] / max,
  }))

  return {
    bars,
    axisStart: formatClock(probes.buckets[0].start),
    axisEnd: 'now',
    hasHistory: true,
  }
}

// ── facts strip ──────────────────────────────────────────────────────────

export type FactTone = 'ok' | 'warn' | 'bad' | 'neutral' | 'dim'

export interface FactCell {
  label: string
  value: string
  sub: string
  tone: FactTone
}

function healthFact(detail: ConnectionDetail): FactCell {
  const { connection, probes } = detail
  if (connection.health === 'unreachable' || connection.health === 'auth_failed') {
    return {
      label: 'Health',
      value: healthLabel(connection.health) ?? 'Unreachable',
      sub: probes.consecutive_failures > 0 ? plural(probes.consecutive_failures, 'failed probe') : '—',
      tone: 'bad',
    }
  }
  if (connection.health === 'missing_select') {
    return { label: 'Health', value: 'No read access', sub: 'Check grants', tone: 'bad' }
  }
  if (connection.health === 'read_write') {
    return {
      label: 'Health',
      value: healthLabel(connection.health) ?? 'Read-write',
      sub: 'over-privileged role',
      tone: 'warn',
    }
  }
  if (connection.health === 'untested') {
    return { label: 'Health', value: 'Untested', sub: '—', tone: 'neutral' }
  }
  return {
    label: 'Health',
    value: formatLatency(connection.latency_ms),
    sub:
      probes.p50_latency_ms !== null
        ? `p50 ${probes.p50_latency_ms} ms over ${probes.window_hours} h`
        : '—',
    tone: 'ok',
  }
}

/**
 * Role privilege level is a security claim, so it's only asserted when a
 * probe actually confirmed it. `read_write` is itself the confirmed-writable
 * health status; `ok`/`slow` both mean the last probe succeeded *and*
 * checked the role (that's the only reason `read_write` exists as a
 * separate status from `ok`), so `read-only` is earned there too.
 * `untested` has never been checked, so it says so rather than assume the
 * safe case. A failed probe (`unreachable`/`auth_failed`) leaves this blank
 * rather than guessing: `ConnectionDetail` only carries the connection's
 * *current* health, not a separately-retained "last confirmed privilege"
 * fact, so we genuinely don't know whether the role was read-only or
 * read-write as of the last time it was reachable.
 */
function roleFact(detail: ConnectionDetail): FactCell {
  const health = detail.connection.health

  if (health === 'read_write') {
    return { label: 'Role', value: detail.connection.username, sub: 'read-write', tone: 'warn' }
  }
  if (health === 'missing_select') {
    return { label: 'Role', value: detail.connection.username, sub: 'No readable tables', tone: 'warn' }
  }
  if (health === 'ok' || health === 'slow') {
    return { label: 'Role', value: detail.connection.username, sub: 'read-only', tone: 'neutral' }
  }
  if (health === 'untested') {
    return { label: 'Role', value: detail.connection.username, sub: 'not verified', tone: 'neutral' }
  }
  // unreachable / auth_failed
  return { label: 'Role', value: detail.connection.username, sub: '', tone: 'neutral' }
}

function serverFact(detail: ConnectionDetail): FactCell {
  const { connection } = detail
  const down = connection.health === 'unreachable' || connection.health === 'auth_failed'

  if (down) {
    return {
      label: 'Server',
      value: 'unknown',
      // Only claim a version was ever seen if one genuinely was recorded.
      sub: connection.server_version ? `last seen ${connection.server_version}` : '',
      tone: 'dim',
    }
  }

  if (!connection.server_version) {
    return { label: 'Server', value: '—', sub: '', tone: 'dim' }
  }

  return {
    label: 'Server',
    value: `${engineLabel(connection.engine)} ${connection.server_version}`,
    sub: '',
    tone: 'neutral',
  }
}

function usedByFact(detail: ConnectionDetail): FactCell {
  const { dataset_count, dashboard_count } = detail.blast_radius
  // "see blast radius" only makes sense as a link when there's something on
  // the other end of it — with nothing depending on the connection, it
  // would point at an empty confirmation.
  const hasDependents = dataset_count > 0 || dashboard_count > 0
  return {
    label: 'Used by',
    value: `${plural(dataset_count, 'dataset')} · ${plural(dashboard_count, 'dashboard')}`,
    sub: hasDependents ? 'see blast radius' : '',
    tone: 'neutral',
  }
}

function lastQueryFact(detail: ConnectionDetail, now: number): FactCell {
  const at = detail.connection.last_query_at
  return {
    label: 'Last query',
    value: formatRelativeQuery(at, now),
    sub: at ? 'by the insight agent' : '',
    tone: at ? 'neutral' : 'dim',
  }
}

export function buildFacts(detail: ConnectionDetail, opts: { now: number }): FactCell[] {
  if (detail.connection.engine === 'file') return [usedByFact(detail), lastQueryFact(detail, opts.now)]
  return [
    healthFact(detail),
    roleFact(detail),
    serverFact(detail),
    usedByFact(detail),
    lastQueryFact(detail, opts.now),
  ]
}

// ── dataset status + routing ────────────────────────────────────────────

export type DatasetStatusKind = 'no-semantic-layer' | 'drift' | 'blocked' | 'stale' | 'fresh'
export type DatasetStatusTone = 'thin' | 'drift' | 'blocked' | 'ok'

export interface DatasetStatus {
  kind: DatasetStatusKind
  tone: DatasetStatusTone
  label: string
}

export interface DatasetStatusOptions {
  connectionDown: boolean
  /** Connection just came back — datasets on it are stale until their next refresh. */
  justRecovered?: boolean
}

/**
 * Precedence is deliberate, per design note 04: a missing semantic layer and
 * drift both outrank `blocked`, because those two genuinely need a human and
 * a downed connection doesn't explain either of them. `blocked` only wins
 * once those are ruled out — one incident, one alarm, attributed upstream.
 */
export function datasetStatus(
  dataset: ConnectionDatasetSummary,
  opts: DatasetStatusOptions,
): DatasetStatus {
  if (!dataset.has_semantic_layer) {
    return { kind: 'no-semantic-layer', tone: 'thin', label: 'No semantic layer' }
  }
  if (dataset.drift_column_count > 0) {
    return { kind: 'drift', tone: 'drift', label: `Drift · ${dataset.drift_column_count} cols` }
  }
  if (opts.connectionDown) {
    return { kind: 'blocked', tone: 'blocked', label: 'Blocked · connection' }
  }
  if (opts.justRecovered) {
    return { kind: 'stale', tone: 'thin', label: 'Stale · refresh queued' }
  }
  return { kind: 'fresh', tone: 'ok', label: 'Fresh' }
}

export interface DatasetRoute {
  path: string
  hash: 'schema' | 'semantic'
  tabLabel: 'Schema' | 'Semantic layer'
  detail: string
}

/**
 * `null` when blocked — per note 06, there is nothing to fix inside a
 * dataset whose source is down, so the row refuses to navigate and the page
 * should point back at the verdict instead.
 */
export function datasetRoute(
  dataset: ConnectionDatasetSummary,
  status: DatasetStatus,
): DatasetRoute | null {
  const path = routePath('datasetSettings', { datasetId: dataset.id })

  if (status.kind === 'blocked') return null

  if (status.kind === 'no-semantic-layer') {
    return {
      path,
      hash: 'semantic',
      tabLabel: 'Semantic layer',
      detail: 'narrative — nothing described yet',
    }
  }

  if (status.kind === 'drift') {
    return {
      path,
      hash: 'semantic',
      tabLabel: 'Semantic layer',
      detail: `drift review · ${dataset.drift_column_count} columns waiting`,
    }
  }

  // stale and fresh both land on Schema — the data itself isn't in question,
  // only its recency, which the Datasets tab already communicates.
  return {
    path,
    hash: 'schema',
    tabLabel: 'Schema',
    detail: 'profile, columns and starter questions',
  }
}

export interface DatasetChatRoute {
  path: string
  /** Set only when opening chat would run queries against a downed connection. */
  warning: string | null
}

/** Chat is never blocked outright — it's the shift-enter / chat-icon escape
 * hatch from any row, blocked or not — but a downed connection still owes the
 * user a warning that the queries inside will fail. */
export function datasetChatRoute(
  dataset: ConnectionDatasetSummary,
  opts: { connectionDown: boolean },
): DatasetChatRoute {
  return {
    path: routePath('datasetChat', { datasetId: dataset.id }),
    warning: opts.connectionDown ? 'Queries will fail until the connection is back.' : null,
  }
}

export function formatLastRefresh(lastRefreshedAt: string | null, now: number): string {
  return formatRelativeQuery(lastRefreshedAt, now)
}

/** `"12 cols described"` or `"not described"` — never a bare column count with
 * no context, and never claims description on a dataset that has none. */
export function describedColumnsLabel(dataset: ConnectionDatasetSummary): string {
  if (!dataset.has_semantic_layer || dataset.described_column_count === 0) {
    return 'not described'
  }
  return `${dataset.described_column_count} cols described`
}

// ── relations (Tables tab) index ────────────────────────────────────────

export type RelationFilterKey = 'notcfg' | 'cfg' | 'all'

export const RELATION_FILTERS: readonly RelationFilterKey[] = ['notcfg', 'cfg', 'all'] as const

export interface RelationIndexState {
  query: string
  filter: RelationFilterKey
  /** Key (`schema.relation`) of the single relation expanded for its peek, if any. */
  expandedKey: string | null
}

export interface RelationRow {
  key: string
  schemaName: string
  relationName: string
  kind: string
  /** `"not analyzed"` when Postgres has no statistics — never a bare `0`. */
  rowEstimateLabel: string
  rowEstimateDim: boolean
  configured: boolean
  /** The dataset this relation resolves to when configured — same target the
   * Datasets tab would route to for it. `null` when unconfigured. */
  datasetId: string | null
  expanded: boolean
  nameSegments: HighlightSegment[]
}

export function relationPreviewSql(row: RelationRow, engine?: ConnectionEngine): string {
  const quote = databaseSettings(engine).identifier_quote
  const schema = row.schemaName.replaceAll(quote, quote + quote)
  const table = row.relationName.replaceAll(quote, quote + quote)
  return `SELECT * FROM ${quote}${schema}${quote}.${quote}${table}${quote} LIMIT 100`
}

export interface RelationGroup {
  schemaName: string
  rows: RelationRow[]
}

export type RelationFilterCounts = Record<RelationFilterKey, number>

export interface RelationEmptyState {
  query: string
}

export interface RelationIndexResult {
  groups: RelationGroup[]
  counts: RelationFilterCounts
  /** `null` unless the filtered + searched set has nothing in it. */
  empty: RelationEmptyState | null
}

function formatRowEstimate(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)} M`
  if (n >= 1_000) return `${Math.round(n / 1_000)} K`
  return String(n)
}

function findConfiguredDataset(
  relation: SchemaRelation,
  datasets: readonly ConnectionDatasetSummary[],
): ConnectionDatasetSummary | null {
  return (
    datasets.find(
      (dataset) =>
        dataset.schema_name === relation.schema_name &&
        dataset.table_name === relation.relation_name,
    ) ?? null
  )
}

function relationKey(relation: SchemaRelation): string {
  return `${relation.schema_name}.${relation.relation_name}`
}

function passesRelationFilter(configured: boolean, filter: RelationFilterKey): boolean {
  if (filter === 'cfg') return configured
  if (filter === 'notcfg') return !configured
  return true
}

function matchesRelationSearch(relation: SchemaRelation, query: string): boolean {
  const needle = normalizeQuery(query)
  if (!needle) return true
  return relationKey(relation).toLowerCase().includes(needle)
}

function toRelationRow(
  relation: SchemaRelation,
  dataset: ConnectionDatasetSummary | null,
  state: RelationIndexState,
): RelationRow {
  const key = relationKey(relation)
  return {
    key,
    schemaName: relation.schema_name,
    relationName: relation.relation_name,
    kind: relation.kind,
    rowEstimateLabel: relation.row_estimate === 0 ? 'not analyzed' : formatRowEstimate(relation.row_estimate),
    rowEstimateDim: relation.row_estimate === 0,
    configured: dataset !== null,
    datasetId: dataset?.id ?? null,
    expanded: state.expandedKey === key,
    nameSegments: highlightSegments(key, state.query),
  }
}

/**
 * Groups by schema in first-seen order, filters by configured status, and
 * searches over `schema.relation` — matching the Datasets tab's own matching
 * so a relation and its configured dataset are unambiguously the same object
 * (design note 05).
 */
export function buildRelationIndex(
  relations: readonly SchemaRelation[],
  datasets: readonly ConnectionDatasetSummary[],
  state: RelationIndexState,
): RelationIndexResult {
  const matched = relations.filter((relation) => matchesRelationSearch(relation, state.query))

  const counts: RelationFilterCounts = { notcfg: 0, cfg: 0, all: 0 }
  for (const filter of RELATION_FILTERS) {
    counts[filter] = matched.filter((relation) =>
      passesRelationFilter(findConfiguredDataset(relation, datasets) !== null, filter),
    ).length
  }

  const visible = matched.filter((relation) =>
    passesRelationFilter(findConfiguredDataset(relation, datasets) !== null, state.filter),
  )

  if (visible.length === 0) {
    return { groups: [], counts, empty: { query: state.query } }
  }

  const bySchema = new Map<string, RelationRow[]>()
  for (const relation of visible) {
    const dataset = findConfiguredDataset(relation, datasets)
    const row = toRelationRow(relation, dataset, state)
    const bucket = bySchema.get(relation.schema_name)
    if (bucket) bucket.push(row)
    else bySchema.set(relation.schema_name, [row])
  }

  const groups: RelationGroup[] = [...bySchema.entries()].map(([schemaName, rows]) => ({
    schemaName,
    rows,
  }))

  return { groups, counts, empty: null }
}

// Removal-impact copy is deliberately NOT derived here. It comes from the
// server (`GET .../connections/{id}/removal-impact`), which is the only
// source that matches real cascade behavior. A client-side estimate used to
// live at this spot and was wrong in the dangerous direction — it claimed
// dashboards and pins merely "stop refreshing" and that conversations "keep
// their answers", when `datasets.connection_id` is ON DELETE CASCADE and all
// three are destroyed.

// ── keyboard map ─────────────────────────────────────────────────────────

export interface KeyboardShortcut {
  keys: string[]
  label: string
}

/** The design's §03 keyboard table as data, so the page binds and documents
 * shortcuts from one source instead of two places drifting apart. */
export const CONNECTION_DETAIL_KEYBOARD_MAP: readonly KeyboardShortcut[] = [
  { keys: ['T'], label: 'Test connection' },
  { keys: ['/'], label: 'Search relations (jumps to the Tables tab)' },
  { keys: ['1', '2', '3'], label: 'Datasets · Tables · Activity' },
  { keys: ['⌫'], label: 'Remove — always through the blast-radius confirmation' },
  { keys: ['⇧', '↵'], label: 'Force Open chat instead of the status-implied tab' },
] as const
