/**
 * Pure, framework-free logic for the Pinned library (redesign — "grouped by
 * dashboard, with rich capped cards", design option 2a).
 *
 * Everything here is a pure function of its inputs so it can be unit-tested in
 * isolation and reused by the page, the cards, and the toolbar without any
 * React or network coupling. Membership ("where is this pin used?") is derived
 * client-side by cross-referencing pins against each dashboard's layout — the
 * pins list already carries freshness state and the dashboards list already
 * carries layouts, so no new backend surface is needed.
 */
import type { Dashboard } from '@/features/dashboards/api'
import type { KeptAnswerChild, KeptAnswerGroup, Pin } from './api'

// ─── Freshness ───────────────────────────────────────────────────────────────

export type FreshnessTier =
  | 'fresh'
  | 'stale'
  | 'failed'
  | 'refreshing'
  | 'stalled'
  | 'empty'
  | 'never'

export interface PinFreshness {
  tier: FreshnessTier
  /** Short human label, e.g. "Fresh · 2h", "Stale · 6d", "Failed". */
  label: string
  /** Relative age of the last successful refresh ("2h", "6d"), null when never. */
  relative: string | null
}

/**
 * A pinned answer is considered stale once its last successful refresh is older
 * than this. It is a presentation heuristic only (the stored SQL is always
 * re-runnable) — surfaced so the library nudges a refresh before the numbers
 * drift too far from the source.
 */
export const STALE_AFTER_MS = 3 * 24 * 60 * 60 * 1000

/**
 * How long a queued refresh may sit before the card stops claiming it is
 * running. A refresh is a background job; if no worker consumes it, nothing
 * ever resolves, and "Refreshing…" forever is a worse answer than saying so.
 */
export const REFRESH_STALLED_AFTER_MS = 2 * 60 * 1000

function parseIso(value: string | null | undefined): number | null {
  if (!value) return null
  const t = Date.parse(value)
  return Number.isNaN(t) ? null : t
}

/** Compact relative age: "just now", "3m", "2h", "6d", "5w". */
export function formatRelativeAge(
  fromIso: string | null | undefined,
  now: Date = new Date(),
): string {
  const from = parseIso(fromIso)
  if (from === null) return ''
  const diffMs = Math.max(0, now.getTime() - from)
  const minutes = Math.floor(diffMs / 60_000)
  if (minutes < 1) return 'just now'
  if (minutes < 60) return `${minutes}m`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `${hours}h`
  const days = Math.floor(hours / 24)
  if (days < 7) return `${days}d`
  const weeks = Math.floor(days / 7)
  return `${weeks}w`
}

/**
 * Classify a pin's refresh state into a single tier + label. Order matters:
 * a hard failure trumps everything; an in-flight refresh trumps age; a pin
 * that has never refreshed is distinct from a stale one.
 */
export function deriveFreshness(pin: Pin, now: Date = new Date()): PinFreshness {
  if (pin.last_refresh_error) {
    return { tier: 'failed', label: 'Failed', relative: null }
  }

  const refreshedAt = parseIso(pin.last_refreshed_at)
  const startedAt = parseIso(pin.last_refresh_started_at)
  const isRefreshing = startedAt !== null && (refreshedAt === null || startedAt > refreshedAt)
  if (isRefreshing) {
    // A refresh is a queued job, and a queue with no worker behind it never
    // answers. Without a bound the card sat on "Refreshing…" forever and the
    // reader had no way to tell a slow refresh from one that will never run.
    if (now.getTime() - startedAt > REFRESH_STALLED_AFTER_MS) {
      return { tier: 'stalled', label: 'Refresh did not finish', relative: null }
    }
    return { tier: 'refreshing', label: 'Refreshing…', relative: null }
  }

  // An empty list is not missing data — it is a query that ran and found
  // nothing, which is a correct answer to a question whose window no longer
  // contains rows. Distinct from `null`, which means never refreshed.
  if (pin.last_result_rows !== null && pin.last_result_rows.length === 0) {
    const relative = formatRelativeAge(pin.last_refreshed_at, now)
    return { tier: 'empty', label: 'No rows in this window', relative }
  }

  if (refreshedAt === null) {
    return { tier: 'never', label: 'Never refreshed', relative: null }
  }

  const relative = formatRelativeAge(pin.last_refreshed_at, now)
  const age = now.getTime() - refreshedAt
  if (age > STALE_AFTER_MS) {
    return { tier: 'stale', label: `Stale · ${relative}`, relative }
  }
  return { tier: 'fresh', label: `Fresh · ${relative}`, relative }
}

// ─── Dashboard membership + grouping ─────────────────────────────────────────

export interface PinDashboardRef {
  id: string
  title: string
}

function activeDashboards(dashboards: Dashboard[]): Dashboard[] {
  return dashboards.filter((d) => !d.soft_deleted_at)
}

function layoutPinIds(dashboard: Dashboard): Set<string> {
  const ids = new Set<string>()
  for (const item of dashboard.layout ?? []) {
    const id = item?.['i']
    if (typeof id === 'string') ids.add(id)
  }
  return ids
}

/** Dashboards (active only) whose layout hosts this pin, in the given order. */
export function dashboardsForPin(pin: Pin, dashboards: Dashboard[]): PinDashboardRef[] {
  return activeDashboards(dashboards)
    .filter((d) => layoutPinIds(d).has(pin.id))
    .map((d) => ({ id: d.id, title: d.title }))
}

/** Footer location label for the flat "All pins" view. */
export function pinLocationLabel(pin: Pin, dashboards: Dashboard[]): string {
  const locs = dashboardsForPin(pin, dashboards)
  if (locs.length === 0) return 'Unused'
  if (locs.length === 1) return locs[0].title
  return `${locs.length} reports`
}

export interface PinGroup {
  dashboardId: string
  dashboardTitle: string
  pins: Pin[]
  /** Pins in this group whose last refresh is stale (age > threshold). */
  staleCount: number
  /** Pins in this group whose last refresh failed. */
  failedCount: number
}

export interface GroupedPins {
  /** Pins not placed on any dashboard — the staging shelf. */
  staging: Pin[]
  /** One group per dashboard that hosts ≥1 of these pins, sorted by title. */
  groups: PinGroup[]
  /** Distinct dashboards hosting ≥1 pin (== groups.length). */
  dashboardCount: number
}

/**
 * Partition pins into a staging shelf (on no dashboard) plus one group per
 * dashboard that hosts at least one of them. A pin placed on several
 * dashboards appears in each of those groups — the library answers "where is
 * this used?", so duplication across groups is intentional and truthful.
 */
export function groupPinsByDashboard(
  pins: Pin[],
  dashboards: Dashboard[],
  now: Date = new Date(),
): GroupedPins {
  const active = activeDashboards(dashboards)
  const membership = active.map((d) => ({ d, ids: layoutPinIds(d) }))

  const staging: Pin[] = []
  const byDashboard = new Map<string, Pin[]>()

  for (const pin of pins) {
    let placed = false
    for (const { d, ids } of membership) {
      if (ids.has(pin.id)) {
        const bucket = byDashboard.get(d.id)
        if (bucket) bucket.push(pin)
        else byDashboard.set(d.id, [pin])
        placed = true
      }
    }
    if (!placed) staging.push(pin)
  }

  const groups: PinGroup[] = active
    .filter((d) => byDashboard.has(d.id))
    .map((d) => {
      const groupPins = byDashboard.get(d.id) ?? []
      let staleCount = 0
      let failedCount = 0
      for (const p of groupPins) {
        const tier = deriveFreshness(p, now).tier
        if (tier === 'failed') failedCount += 1
        else if (tier === 'stale') staleCount += 1
      }
      return {
        dashboardId: d.id,
        dashboardTitle: d.title,
        pins: groupPins,
        staleCount,
        failedCount,
      }
    })
    .sort((a, b) => a.dashboardTitle.localeCompare(b.dashboardTitle))

  return { staging, groups, dashboardCount: groups.length }
}

/** Secondary group summary, e.g. "1 needs attention", "2 stale", or "". */
export function groupStatusSummary(group: PinGroup): string {
  if (group.failedCount > 0) {
    return `${group.failedCount} needs attention`
  }
  if (group.staleCount > 0) {
    return `${group.staleCount} stale`
  }
  return ''
}

// ─── Search + sort ───────────────────────────────────────────────────────────

/** Case-insensitive substring match over title + original question. */
export function filterPins(pins: Pin[], query: string): Pin[] {
  const q = query.trim().toLowerCase()
  if (!q) return pins
  return pins.filter(
    (p) =>
      p.title.toLowerCase().includes(q) || (p.original_question ?? '').toLowerCase().includes(q),
  )
}

/** Search complete saved Answers across their preserved prose and all child visuals. */
export function filterKeptAnswerGroups(groups: KeptAnswerGroup[], query: string): KeptAnswerGroup[] {
  const q = query.trim().toLowerCase()
  if (!q) return groups
  return groups.filter((group) =>
    [group.title, group.original_question, group.original_markdown, ...group.items.map(({ pin }) => `${pin.title} ${pin.original_question}`)]
      .some((value) => value.toLowerCase().includes(q)),
  )
}

export type SortMode = 'recent' | 'title' | 'attention'

const TIER_PRIORITY: Record<FreshnessTier, number> = {
  failed: 0,
  // A stalled refresh needs a person as much as a failure does — it just is
  // not the pin's fault — so it sorts right behind one.
  stalled: 1,
  stale: 2,
  // An empty window is worth noticing before a merely old pin: the question
  // still runs, but it has stopped returning anything.
  empty: 3,
  refreshing: 4,
  never: 5,
  fresh: 6,
}

/** Stable sort by the chosen mode (does not mutate the input array). */
export function sortPins(pins: Pin[], mode: SortMode, now: Date = new Date()): Pin[] {
  const copy = [...pins]
  if (mode === 'title') {
    return copy.sort((a, b) => a.title.localeCompare(b.title))
  }
  if (mode === 'attention') {
    return copy.sort((a, b) => {
      const pa = TIER_PRIORITY[deriveFreshness(a, now).tier]
      const pb = TIER_PRIORITY[deriveFreshness(b, now).tier]
      if (pa !== pb) return pa - pb
      return recencyDelta(a, b)
    })
  }
  return copy.sort(recencyDelta)
}

/** A complete Answer needs attention when any of its visuals does. */
export function sortKeptAnswerGroups(groups: KeptAnswerGroup[], mode: SortMode, now: Date): KeptAnswerGroup[] {
  const attention = (group: KeptAnswerGroup) => Math.min(6, ...group.items.map(({ pin }) => TIER_PRIORITY[deriveFreshness(pin, now).tier]))
  return [...groups].sort((a, b) => {
    if (mode === 'title') return a.title.localeCompare(b.title) || recencyDelta(a, b)
    if (mode === 'attention') return attention(a) - attention(b) || recencyDelta(a, b)
    return recencyDelta(a, b)
  })
}

function recencyDelta(a: { created_at: string; id: string }, b: { created_at: string; id: string }): number {
  const ta = parseIso(a.created_at) ?? 0
  const tb = parseIso(b.created_at) ?? 0
  if (ta !== tb) return tb - ta
  return b.id.localeCompare(a.id)
}

// ─── Widget-type eyebrow ─────────────────────────────────────────────────────

const WIDGET_LABELS: Record<string, string> = {
  single_number: 'Single number',
  time_trend: 'Time trend',
  ranked_breakdown: 'Ranked breakdown',
  tabular: 'Table',
  pivot_table: 'Pivot table',
  prose: 'Narrative',
  section_heading: 'Section',
}

/**
 * Human eyebrow for a pin's widget, e.g. "Ranked breakdown" or "Table · 42
 * rows". Row count is appended for tabular/pivot widgets when known.
 */
export function widgetTypeLabel(pin: Pin): string {
  const widget = (pin.widget_spec?.['widget'] as string | undefined) ?? ''
  const base = WIDGET_LABELS[widget] ?? 'Kept Answer'
  if ((widget === 'tabular' || widget === 'pivot_table') && pin.last_result_rows) {
    const n = pin.last_result_rows.length
    return `${base} · ${n} ${n === 1 ? 'row' : 'rows'}`
  }
  return base
}

/** Never associate a saved narrative with cached rows from a different recipe. */
export function savedVisualPin(item: KeptAnswerChild): Pin {
  const matchingRows = item.pin.last_result_version_id === item.saved_pin_version_id
  return {
    ...item.pin,
    sql: item.recipe_version?.sql ?? item.pin.sql,
    widget_spec: item.recipe_version?.widget_spec ?? item.pin.widget_spec,
    last_result_rows: matchingRows ? item.pin.last_result_rows : null,
    result_is_stale: !matchingRows,
    last_refresh_error: matchingRows ? item.pin.last_refresh_error : 'Refresh this visual to load results for its saved recipe.',
  }
}

// ─── Opening a linked Kept Answer ────────────────────────────────────────────

export type LinkedAnswerTarget =
  | { kind: 'answer'; answer: KeptAnswerGroup }
  | { kind: 'visual'; pin: Pin }
  | { kind: 'unavailable'; message: string }

/**
 * What a `?answer=<id>[&visual=<visualId>]` link opens on this Dataset's page.
 * An Answer from another Dataset, an archived or deleted one, or a visual that is
 * not in the Answer opens nothing, with a message, rather than something else.
 */
export function resolveLinkedAnswer(
  answer: KeptAnswerGroup,
  datasetId: string | undefined,
  visualId: string | null,
): LinkedAnswerTarget {
  if (answer.dataset_id !== datasetId || answer.archived_at || answer.soft_deleted_at) {
    return { kind: 'unavailable', message: 'Could not open this saved Answer.' }
  }
  if (visualId === null) return { kind: 'answer', answer }
  const item = answer.items.find((child) => child.visual_id === visualId)
  if (!item) return { kind: 'unavailable', message: 'Could not open this saved visual.' }
  return { kind: 'visual', pin: savedVisualPin(item) }
}
