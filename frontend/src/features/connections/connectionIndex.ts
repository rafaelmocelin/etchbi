/**
 * Connections index — the pure derivation layer behind the connections page.
 *
 * Search matching, filter predicates, sort comparators, group assembly, the
 * health-status vocabulary (label / pill-vs-dot presentation / remedy), the
 * attention roll-up, and the delete blast-radius all live here as I/O-free
 * functions so they can be unit-tested directly. `ConnectionsPage` owns only
 * view state + wiring.
 */

import { hasConnectionFailure, type FailedHealth } from '@/lib/connectionHealth'

import type { ConnectionHealthStatus, ConnectionSummary } from './api'
import { engineLabel } from './connectionEngine'

// ── vocabulary ──────────────────────────────────────────────────────────────

export type ConnectionGrouping = 'origin' | 'none' | 'health' | 'host'
export type ConnectionFilterKey = 'all' | 'attention' | 'unused' | 'samples'
export type ConnectionSortKey = 'name' | 'uses' | 'recent' | 'health'

/** Cycle order for the grouping chip. `origin` is the default. */
export const CONNECTION_GROUPINGS: readonly ConnectionGrouping[] = [
  'origin',
  'none',
  'health',
  'host',
] as const

export const CONNECTION_FILTERS: readonly ConnectionFilterKey[] = [
  'all',
  'attention',
  'unused',
  'samples',
] as const

export function isConnectionGrouping(value: unknown): value is ConnectionGrouping {
  return (
    value === 'origin' || value === 'none' || value === 'health' || value === 'host'
  )
}

export const SAMPLE_GROUP_KEY = 'samples'

// ── identity ────────────────────────────────────────────────────────────────

/** The mono subtitle that replaces the four labelled card columns. */
export function dsn(connection: ConnectionSummary): string {
  if (connection.engine === 'file') return engineLabel(connection.engine)
  return `${connection.username}@${connection.host}:${connection.port}/${connection.database_name}`
}

/**
 * A connection needs attention only for genuine failures. `slow` is still
 * reachable — latency is the story there, not a warning — and `untested`
 * simply means no probe has run yet, not that one failed. Only the
 * states that mean "this connection is currently broken" get colour.
 */
export function needsAttention(connection: ConnectionSummary): boolean {
  return connection.engine !== 'file' && hasConnectionFailure(connection.health)
}

// ── search ──────────────────────────────────────────────────────────────────

export function normalizeQuery(query: string): string {
  return query.trim().toLowerCase()
}

/** Matches the connection name or any part of its DSN (host, database, user). */
export function matchesSearch(connection: ConnectionSummary, query: string): boolean {
  const needle = normalizeQuery(query)
  if (!needle) return true
  return (
    connection.name.toLowerCase().includes(needle) ||
    connection.host.toLowerCase().includes(needle) ||
    connection.database_name.toLowerCase().includes(needle) ||
    connection.username.toLowerCase().includes(needle)
  )
}

export interface HighlightSegment {
  text: string
  match: boolean
}

/** Splits `text` into alternating plain / matched segments for `.mark` shading. */
export function highlightSegments(
  text: string,
  query: string,
): HighlightSegment[] {
  const needle = normalizeQuery(query)
  if (!needle) return [{ text, match: false }]

  const haystack = text.toLowerCase()
  const segments: HighlightSegment[] = []
  let cursor = 0

  for (;;) {
    const at = haystack.indexOf(needle, cursor)
    if (at < 0) break
    if (at > cursor) segments.push({ text: text.slice(cursor, at), match: false })
    segments.push({ text: text.slice(at, at + needle.length), match: true })
    cursor = at + needle.length
  }

  if (cursor < text.length) {
    segments.push({ text: text.slice(cursor), match: false })
  }
  return segments.length > 0 ? segments : [{ text, match: false }]
}

// ── filters ─────────────────────────────────────────────────────────────────

export function passesFilter(
  connection: ConnectionSummary,
  filter: ConnectionFilterKey,
): boolean {
  switch (filter) {
    case 'attention':
      return needsAttention(connection)
    case 'unused':
      return connection.dataset_count === 0
    case 'samples':
      return connection.is_sample
    default:
      return true
  }
}

export type ConnectionFilterCounts = Record<ConnectionFilterKey, number>

/**
 * Segment counts are computed against the *search-matched* set so the numbers
 * describe what each segment would actually show.
 */
export function filterCounts(
  connections: readonly ConnectionSummary[],
): ConnectionFilterCounts {
  const counts: ConnectionFilterCounts = {
    all: 0,
    attention: 0,
    unused: 0,
    samples: 0,
  }
  for (const filter of CONNECTION_FILTERS) {
    counts[filter] = connections.filter((connection) =>
      passesFilter(connection, filter),
    ).length
  }
  return counts
}

// ── sorting ─────────────────────────────────────────────────────────────────

function nameKey(connection: ConnectionSummary): string {
  return connection.name
}

function usesWeight(connection: ConnectionSummary): number {
  // Datasets are the direct dependency at the connection level — a broken
  // connection breaks every dataset on it immediately, where a dashboard only
  // breaks transitively through those datasets.
  return connection.dataset_count * 2 + connection.dashboard_count
}

function lastQueryMs(connection: ConnectionSummary): number | null {
  if (!connection.last_query_at) return null
  const parsed = Date.parse(connection.last_query_at)
  return Number.isNaN(parsed) ? null : parsed
}

/** Higher = louder. Drives the `health` sort and the `health` grouping. */
export function healthRank(status: ConnectionHealthStatus): number {
  switch (status) {
    case 'unreachable':
      return 5
    case 'auth_failed':
      return 4
    case 'missing_select':
    case 'read_write':
      return 3
    case 'untested':
      return 2
    case 'slow':
      return 1
    default:
      return 0 // ok
  }
}

export function sortConnections(
  connections: readonly ConnectionSummary[],
  sort: ConnectionSortKey,
): ConnectionSummary[] {
  const byName = (a: ConnectionSummary, b: ConnectionSummary) =>
    nameKey(a).localeCompare(nameKey(b))

  return [...connections].sort((a, b) => {
    switch (sort) {
      case 'uses':
        return usesWeight(b) - usesWeight(a) || byName(a, b)
      case 'recent': {
        // Most recently queried first; a connection that has never been
        // queried always sorts last.
        const left = lastQueryMs(a) ?? Number.NEGATIVE_INFINITY
        const right = lastQueryMs(b) ?? Number.NEGATIVE_INFINITY
        return right - left || byName(a, b)
      }
      case 'health':
        return healthRank(b.health) - healthRank(a.health) || byName(a, b)
      default:
        return byName(a, b)
    }
  })
}

// ── grouping ────────────────────────────────────────────────────────────────

export interface ConnectionGroup {
  /** Stable key for collapse state. */
  key: string
  /** `null` for the single implicit group under `Group: none`. */
  label: string | null
  tag: string | null
  meta: string | null
  items: ConnectionSummary[]
  /** Only set on the sample roll-up group — drives "Remove N unused". */
  cleanupCount?: number
}

function plural(count: number, singular: string, pluralForm?: string): string {
  return `${count} ${count === 1 ? singular : (pluralForm ?? `${singular}s`)}`
}

function groupMeta(items: readonly ConnectionSummary[]): string {
  const datasets = items.reduce((sum, connection) => sum + connection.dataset_count, 0)
  return `${plural(items.length, 'connection')} · ${plural(datasets, 'dataset')}`
}

export function groupConnections(
  connections: readonly ConnectionSummary[],
  grouping: ConnectionGrouping,
): ConnectionGroup[] {
  if (grouping === 'none') {
    return [
      { key: 'all', label: null, tag: null, meta: null, items: [...connections] },
    ]
  }

  if (grouping === 'health') {
    const attention = connections.filter(needsAttention)
    const untested = connections.filter((connection) => connection.health === 'untested')
    const healthy = connections.filter(
      (connection) => !needsAttention(connection) && connection.health !== 'untested',
    )
    return [
      {
        key: 'attention',
        label: 'Needs attention',
        tag: null,
        meta: groupMeta(attention),
        items: attention,
      },
      {
        key: 'untested',
        label: 'Untested',
        tag: null,
        meta: groupMeta(untested),
        items: untested,
      },
      {
        key: 'healthy',
        label: 'Healthy',
        tag: null,
        meta: groupMeta(healthy),
        items: healthy,
      },
    ].filter((group) => group.items.length > 0)
  }

  if (grouping === 'host') {
    const byHost = new Map<string, ConnectionSummary[]>()
    for (const connection of connections) {
      const bucket = byHost.get(connection.host)
      if (bucket) bucket.push(connection)
      else byHost.set(connection.host, [connection])
    }
    return [...byHost.entries()].map(([host, items]) => ({
      key: `host:${host}`,
      label: host,
      tag: null,
      meta: groupMeta(items),
      items,
    }))
  }

  // grouping === 'origin' (default): real connections are the primary list;
  // every auto-provisioned sample collapses into one roll-up group, because
  // re-running the sample flow otherwise leaves a graveyard of near-identical
  // rows that never gets cleaned up on its own.
  const real = connections.filter((connection) => !connection.is_sample)
  const samples = connections.filter((connection) => connection.is_sample)

  const groups: ConnectionGroup[] = [
    { key: 'real', label: 'Your databases', tag: null, meta: groupMeta(real), items: real },
  ]
  if (samples.length > 0) {
    groups.push({
      key: SAMPLE_GROUP_KEY,
      label: 'Sample connections',
      tag: 'Auto-provisioned',
      meta: groupMeta(samples),
      items: samples,
      cleanupCount: samples.filter((connection) => connection.dataset_count === 0).length,
    })
  }
  return groups.filter((group) => group.items.length > 0)
}

// ── the whole derivation ────────────────────────────────────────────────────

export interface ConnectionIndexState {
  query: string
  filter: ConnectionFilterKey
  grouping: ConnectionGrouping
  sort: ConnectionSortKey
  collapsedGroups?: ReadonlySet<string>
}

export interface ConnectionIndexResult {
  groups: ConnectionGroup[]
  /** Everything that survived search + filter, in sort order. */
  visible: ConnectionSummary[]
  /** Cursor targets — excludes connections inside collapsed groups. */
  cursorable: ConnectionSummary[]
  visibleCount: number
  totalCount: number
  /** `"9"` when nothing is hidden, `"3 / 9"` when search or a filter narrows it. */
  countLabel: string
  counts: ConnectionFilterCounts
  isFiltered: boolean
}

export function buildConnectionIndex(
  connections: readonly ConnectionSummary[],
  state: ConnectionIndexState,
): ConnectionIndexResult {
  const collapsed = state.collapsedGroups ?? new Set<string>()

  const matched = connections.filter((connection) =>
    matchesSearch(connection, state.query),
  )
  const visible = sortConnections(
    matched.filter((connection) => passesFilter(connection, state.filter)),
    state.sort,
  )
  const groups = groupConnections(visible, state.grouping)
  const cursorable = groups.flatMap((group) =>
    collapsed.has(group.key) ? [] : group.items,
  )

  return {
    groups,
    visible,
    cursorable,
    visibleCount: visible.length,
    totalCount: connections.length,
    countLabel:
      visible.length === connections.length
        ? `${connections.length}`
        : `${visible.length} / ${connections.length}`,
    counts: filterCounts(matched),
    isFiltered: normalizeQuery(state.query) !== '' || state.filter !== 'all',
  }
}

// ── formatting ──────────────────────────────────────────────────────────────

/** `"34 ms"` below a second, `"1.9 s"` at or above it. Null-safe. */
export function formatLatency(ms: number | null): string {
  if (ms === null) return '—'
  if (ms >= 1000) return `${(ms / 1000).toFixed(1)} s`
  return `${ms} ms`
}

/** "just now" · "12 min ago" · "3 hr ago" · "yesterday" · "5 days ago" · "never" */
export function formatRelativeQuery(
  lastQueryAt: string | null,
  now: number = Date.now(),
): string {
  if (!lastQueryAt) return 'never'
  const parsed = Date.parse(lastQueryAt)
  if (Number.isNaN(parsed)) return 'never'

  const minutes = Math.floor((now - parsed) / 60_000)
  if (minutes < 1) return 'just now'
  if (minutes < 60) return `${minutes} min ago`
  if (minutes < 1_440) return `${Math.round(minutes / 60)} hr ago`
  if (minutes < 2_880) return 'yesterday'
  return `${Math.round(minutes / 1_440)} days ago`
}

/**
 * "2 unreachable · 1 over-privileged · 11 connections", degrading to an
 * all-clear when nothing is broken.
 *
 * Never claims "all healthy" while connections remain unprobed. Asserting
 * health we haven't measured is the exact failure this page exists to fix —
 * the old page made a rotated password look identical to a working warehouse,
 * and an untested connection is unknown, not fine.
 */
export function subtitleLine(connections: readonly ConnectionSummary[]): string {
  if (connections.length === 0) return 'No connections yet'

  const unreachable = connections.filter((c) => c.health === 'unreachable').length
  const authFailed = connections.filter((c) => c.health === 'auth_failed').length
  const overPrivileged = connections.filter((c) => c.health === 'read_write').length
  const missingSelect = connections.filter((c) => c.health === 'missing_select').length
  const untested = connections.filter((c) => c.health === 'untested').length

  const parts: string[] = []
  if (unreachable > 0) parts.push(`${unreachable} unreachable`)
  if (authFailed > 0) parts.push(`${authFailed} auth failed`)
  if (overPrivileged > 0) parts.push(`${overPrivileged} over-privileged`)
  if (missingSelect > 0) parts.push(`${missingSelect} without read access`)

  const total = plural(connections.length, 'connection')
  if (parts.length > 0) return `${parts.join(' · ')} · ${total}`
  if (untested === connections.length) return `${total} · never tested`
  if (untested > 0) return `${total} · ${untested} untested`
  return `${total} · all healthy`
}

// ── health vocabulary ───────────────────────────────────────────────────────

/**
 * The design's §03 status table as data, so the page never hardcodes copy.
 * `ok` and `slow` return `null` — they render as a dot, never a pill.
 */
export function healthLabel(status: ConnectionHealthStatus): string | null {
  switch (status) {
    case 'unreachable':
      return 'Unreachable'
    case 'auth_failed':
      return 'Auth failed'
    case 'missing_select':
      return 'No read access'
    case 'read_write':
      return 'Read-write'
    case 'untested':
      return 'Untested'
    default:
      return null
  }
}

export type HealthPillTone = 'failed' | 'drift' | 'pending'
export type HealthDotTone = 'ok' | 'warn'

export interface HealthPillPresentation {
  kind: 'pill'
  label: string
  tone: HealthPillTone
}

export interface HealthDotPresentation {
  kind: 'dot'
  tone: HealthDotTone
}

export type HealthPresentation = HealthPillPresentation | HealthDotPresentation

/**
 * Tells the row how to render its health signal. `ok`/`slow` are both
 * reachable — latency is the story, so they get a quiet dot rather than a
 * pill that would cry wolf over nothing broken. The three failure states each
 * get a pill in a distinct tone.
 */
export function healthPresentation(status: ConnectionHealthStatus): HealthPresentation {
  switch (status) {
    case 'unreachable':
    case 'missing_select':
    case 'auth_failed':
      return { kind: 'pill', label: healthLabel(status) as string, tone: 'failed' }
    case 'read_write':
      return { kind: 'pill', label: healthLabel(status) as string, tone: 'drift' }
    case 'untested':
      return { kind: 'pill', label: healthLabel(status) as string, tone: 'pending' }
    case 'slow':
      return { kind: 'dot', tone: 'warn' }
    default:
      return { kind: 'dot', tone: 'ok' }
  }
}

/** The single corrective action shown on a failed row. `null` when healthy. */
export function remedyLabel(status: ConnectionHealthStatus): string | null {
  switch (status) {
    case 'unreachable':
      return 'Retry now'
    case 'auth_failed':
      return 'Update password'
    case 'missing_select':
    case 'read_write':
      return 'Copy grant SQL'
    default:
      return null
  }
}

// ── attention roll-up ───────────────────────────────────────────────────────

/** Verb phrases for the single- and multi-offender headlines, per failure kind. */
const ATTENTION_COPY: Record<
  FailedHealth,
  { single: string; plural: string; detail: (connection: ConnectionSummary) => string }
> = {
  unreachable: {
    single: "can't be reached",
    plural: "can't be reached",
    detail: (connection) =>
      `${connection.name} (${dsn(connection)}) didn't respond to the last health check.`,
  },
  auth_failed: {
    single: 'is rejecting its stored password',
    plural: 'are rejecting their stored passwords',
    detail: (connection) =>
      `${connection.name} (${dsn(connection)}) rejected the stored credentials.`,
  },
  missing_select: {
    single: 'has no readable tables or views',
    plural: 'have no readable tables or views',
    detail: (connection) =>
      `${connection.name} (${dsn(connection)}) connected, but its role cannot read any tables or views.`,
  },
  read_write: {
    single: "has write access it shouldn't",
    plural: "have write access they shouldn't",
    detail: (connection) =>
      `${connection.name} (${dsn(connection)}) is connected with a role that can write, not just read.`,
  },
}

/** Downstream damage sentence — the reason a broken connection is urgent. */
function downstreamPhrase(datasetCount: number, dashboardCount: number): string {
  const parts: string[] = []
  if (datasetCount > 0) parts.push(plural(datasetCount, 'dataset'))
  if (dashboardCount > 0) parts.push(plural(dashboardCount, 'dashboard'))
  if (parts.length === 0) return 'Nothing depends on it yet.'
  return `${parts.join(' and ')} may be serving stale answers.`
}

/**
 * The failing row's own blast-radius clause (comp 1a: "One dataset —
 * fin.revenue_daily — has been failing since."). `ConnectionSummary` only
 * carries a count, not the dependent datasets' names, so this states the
 * count honestly rather than naming a dataset it was never given. Rendered
 * after the diagnosis headline and before the verbatim driver error.
 */
export function rowBlastRadiusLine(connection: ConnectionSummary): string {
  return downstreamPhrase(connection.dataset_count, connection.dashboard_count)
}

export interface ConnectionAttentionSummary {
  total: number
  unreachable: number
  authFailed: number
  overPrivileged: number
  headline: string
  detail: string
  /** Set only when exactly one connection needs attention. */
  single: ConnectionSummary | null
}

/** `null` when every connection is healthy — the strip renders only when non-null. */
export function attentionSummary(
  connections: readonly ConnectionSummary[],
): ConnectionAttentionSummary | null {
  const affected = connections.filter(needsAttention)
  if (affected.length === 0) return null

  const unreachable = affected.filter((c) => c.health === 'unreachable').length
  const authFailed = affected.filter((c) => c.health === 'auth_failed').length
  const overPrivileged = affected.filter((c) => c.health === 'read_write').length
  const missingSelect = affected.filter((c) => c.health === 'missing_select').length
  const single = affected.length === 1 ? affected[0] : null

  if (single) {
    const copy = ATTENTION_COPY[single.health as FailedHealth]
    return {
      total: 1,
      unreachable,
      authFailed,
      overPrivileged,
      headline: `1 connection ${copy.single}`,
      detail: `${copy.detail(single)} ${downstreamPhrase(single.dataset_count, single.dashboard_count)}`,
      single,
    }
  }

  // A homogeneous group ("2 connections can't be reached") gets the specific
  // verb; a mixed bag of failure kinds falls back to a generic headline.
  const distinctStatuses = new Set(affected.map((c) => c.health))
  const headline =
    distinctStatuses.size === 1
      ? `${affected.length} connections ${ATTENTION_COPY[affected[0].health as FailedHealth].plural}`
      : `${affected.length} connections need attention`

  const parts: string[] = []
  if (unreachable > 0) parts.push(`${unreachable} unreachable`)
  if (authFailed > 0) parts.push(`${authFailed} auth failed`)
  if (overPrivileged > 0) parts.push(`${overPrivileged} over-privileged`)
  if (missingSelect > 0) parts.push(`${missingSelect} without read access`)

  const datasetTotal = affected.reduce((sum, c) => sum + c.dataset_count, 0)
  const dashboardTotal = affected.reduce((sum, c) => sum + c.dashboard_count, 0)

  return {
    total: affected.length,
    unreachable,
    authFailed,
    overPrivileged,
    headline,
    detail: `${parts.join(', ')}. ${downstreamPhrase(datasetTotal, dashboardTotal)}`,
    single: null,
  }
}

// Removal impact is server-derived, not computed here — see the note at the
// same spot in `connectionDetail.ts`. A list-row summary cannot know the real
// cascade scope, and a second estimate that can drift from the server's is
// exactly the failure mode ux-001 exists to remove.
